"""Deterministic interactive standard-input check using blockMesh and setSet."""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path

import numpy as np

from .. import compare as C
from .. import foamfile as ff
from .. import normalise as N
from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, VerificationContext
from .test_recorded_runs import _worker_name, _worker_slots

STDIN_STEP_TIMEOUT = 60.0
STDIN_CHECK_COUNT = 2
_MAX_STDIN_FILE_BYTES = 1 << 20  # 1 MiB cap per candidate mesh/set file
_MAX_STDIN_TOKENS = 100_000
_MAX_MESH_FILES = 64
_MAX_MESH_TOTAL_BYTES = 4 << 20

_CONTROL_DICT = """\
FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      controlDict;
}
application     icoFoam;
startFrom       startTime;
startTime       0;
stopAt          endTime;
endTime         0.02;
deltaT          0.005;
writeControl    timeStep;
writeInterval   2;
purgeWrite      0;
writeFormat     ascii;
writePrecision  6;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;
"""

_BLOCK_MESH_DICT = """\
FoamFile
{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}
scale   0.1;
vertices
(
    (0 0 0)
    (1 0 0)
    (1 1 0)
    (0 1 0)
    (0 0 0.1)
    (1 0 0.1)
    (1 1 0.1)
    (0 1 0.1)
);
blocks
(
    hex (0 1 2 3 4 5 6 7) (5 5 1) simpleGrading (1 1 1)
);
edges
(
);
boundary
(
    movingWall
    {
        type wall;
        faces
        (
            (3 7 6 2)
        );
    }
    fixedWalls
    {
        type wall;
        faces
        (
            (0 4 7 3)
            (2 6 5 1)
            (1 5 4 0)
        );
    }
    frontAndBack
    {
        type empty;
        faces
        (
            (0 3 2 1)
            (4 5 6 7)
        );
    }
);
"""

# 5x5x1 cavity on [0, 0.1] x [0, 0.1] x [0, 0.01]:
# cell centres are (0.01 + 0.02*i, 0.01 + 0.02*j, 0.005) with cell index i + 5*j.
# Session A: (0 0 0)..(0.04 0.04 0.01) -> {0, 1, 5, 6} (4 cells),
#            add (0.04 0 0)..(0.06 0.02 0.01) -> {0, 1, 2, 5, 6} (5 cells).
# Session B: (0.04 0.04 0)..(0.1 0.1 0.01) -> {12, 13, 14, 17, 18, 19, 22, 23, 24} (9 cells),
#            subset (0.06 0.06 0)..(0.1 0.1 0.01) -> {18, 19, 23, 24} (4 cells).
_STDIN_SESSIONS = (
    (
        "stdinSet",
        (
            b"cellSet stdinSet new boxToCell (0 0 0) (0.04 0.04 0.01)\n"
            b"cellSet stdinSet add boxToCell (0.04 0 0) (0.06 0.02 0.01)\n"
            b"quit\n"
        ),
        (4, 5),
        {0, 1, 2, 5, 6},
    ),
    (
        "upperSet",
        (
            b"cellSet upperSet new boxToCell (0.04 0.04 0) (0.1 0.1 0.01)\n"
            b"cellSet upperSet subset boxToCell (0.06 0.06 0) (0.1 0.1 0.01)\n"
            b"quit\n"
        ),
        (9, 4),
        {18, 19, 23, 24},
    ),
)

_EXPECTED_POINTS = 72
_EXPECTED_FACES = 110
_EXPECTED_INTERNAL_FACES = 40
_EXPECTED_CELLS_COUNT = 25
_EXPECTED_PATCHES = {"movingWall": 5, "fixedWalls": 15, "frontAndBack": 50}
_PROMPT_LINE = "Please type 'help', 'quit' or a set command after prompt."


def _clamped_timeout(deadline: float | None, step: str) -> tuple[float, bool]:
    timeout = STDIN_STEP_TIMEOUT
    if deadline is None:
        return timeout, False
    left = deadline - time.time()
    if left <= 0:
        raise EvaluationError(f"verifier deadline reached before starting stdin {step}")
    if left < timeout:
        return left, True
    return timeout, False


def _read_bounded_foam(root: str, rel: str) -> tuple[ff.Dict | None, str]:
    """Read and parse a candidate FoamFile with strict size, token, and error containment."""
    if not R._regular(root, rel):
        return None, f"{rel} missing or not a regular file"
    full = os.path.join(root, rel)
    try:
        size = os.path.getsize(full)
        if size > _MAX_STDIN_FILE_BYTES:
            return None, f"{rel} exceeds {_MAX_STDIN_FILE_BYTES} byte limit"
        with open(full, "rb") as f:
            raw = f.read(_MAX_STDIN_FILE_BYTES + 1)
        if len(raw) > _MAX_STDIN_FILE_BYTES:
            return None, f"{rel} exceeds {_MAX_STDIN_FILE_BYTES} byte limit"
        doc = ff.parse(raw, decompress=False, max_tokens=_MAX_STDIN_TOKENS)
    except Exception as e:  # noqa: BLE001 - Candidate output may be arbitrarily malformed.
        return None, f"{rel} is not a valid OpenFOAM file: {type(e).__name__}: {e}"
    return doc, ""


def _header_field(doc: ff.Dict, key: str) -> str | None:
    hdr_val = doc.get("FoamFile")
    if (
        not isinstance(hdr_val, list)
        or not hdr_val
        or not isinstance(hdr_val[0], ff.Dict)
    ):
        return None
    val = hdr_val[0].get(key)
    if not isinstance(val, list) or not val:
        return None
    return str(val[0])


def _verify_cellset_file(
    root: str,
    rel: str,
    *,
    expected_name: str = "stdinSet",
    expected_cells: set[int] | None = None,
) -> tuple[bool, str]:
    target_cells = {0, 1, 2, 5, 6} if expected_cells is None else expected_cells
    doc, err = _read_bounded_foam(root, rel)
    if doc is None:
        return False, err
    if not doc.has_leading_header:
        return False, f"{rel} missing leading FoamFile header"
    cls = _header_field(doc, "class")
    obj = _header_field(doc, "object")
    if cls != "cellSet":
        return False, f"{rel} expected class cellSet, got {cls!r}"
    if obj != expected_name:
        return False, f"{rel} expected object {expected_name}, got {obj!r}"
    labels = C._extract_label_list(doc)
    if labels is None:
        return False, f"{rel} does not contain a valid integer label list"
    got = [int(x) for x in labels]
    if len(got) != len(target_cells) or set(got) != target_cells:
        return (
            False,
            f"{rel} expected cells {sorted(target_cells)}, got {sorted(got)[:10]} (len {len(got)})",
        )
    return True, ""


def _verify_poly_mesh(root: str) -> tuple[bool, str]:
    """Validate that candidate blockMesh built the expected 5x5x1 cavity polyMesh."""
    # 1. points: 72 3D coordinates spanning [0, 0.1] x [0, 0.1] x [0, 0.01].
    pts_doc, err = _read_bounded_foam(root, "constant/polyMesh/points")
    if pts_doc is None:
        return False, err
    if _header_field(pts_doc, "class") != "vectorField":
        return False, "constant/polyMesh/points expected class vectorField"
    pts_bare = [vals for k, vals in pts_doc.entries if k is None]
    if (
        len(pts_bare) != 1
        or len(pts_bare[0]) != 2
        or not isinstance(pts_bare[0][0], ff.Num)
        or not pts_bare[0][0].is_int
        or int(pts_bare[0][0].text) != _EXPECTED_POINTS
        or not isinstance(pts_bare[0][1], ff.Arr)
        or pts_bare[0][1].data.shape != (_EXPECTED_POINTS, 3)
    ):
        return (
            False,
            f"constant/polyMesh/points must contain {_EXPECTED_POINTS} 3D points",
        )
    coords = np.asarray(pts_bare[0][1].data, dtype=float)
    if not np.all(np.isfinite(coords)):
        return False, "constant/polyMesh/points contains non-finite coordinates"
    if not (
        np.allclose(coords.min(axis=0), [0.0, 0.0, 0.0], atol=1e-5)
        and np.allclose(coords.max(axis=0), [0.1, 0.1, 0.01], atol=1e-5)
    ):
        return False, "constant/polyMesh/points bounding box does not match cavity mesh"

    # 2. owner (110 labels in 0..24) and neighbour (40 labels in 0..24).
    for rel, expected_len in (
        ("constant/polyMesh/owner", _EXPECTED_FACES),
        ("constant/polyMesh/neighbour", _EXPECTED_INTERNAL_FACES),
    ):
        doc, err = _read_bounded_foam(root, rel)
        if doc is None:
            return False, err
        if _header_field(doc, "class") != "labelList":
            return False, f"{rel} expected class labelList"
        labels = C._extract_label_list(doc)
        if labels is None or len(labels) != expected_len:
            return False, f"{rel} must contain {expected_len} integer labels"
        if int(labels.min()) < 0 or int(labels.max()) >= _EXPECTED_CELLS_COUNT:
            return False, f"{rel} contains out-of-range cell indices"

    # 3. faces: 110 valid quad faces referencing valid point indices.
    faces_doc, err = _read_bounded_foam(root, "constant/polyMesh/faces")
    if faces_doc is None:
        return False, err
    if _header_field(faces_doc, "class") != "faceList":
        return False, "constant/polyMesh/faces expected class faceList"
    faces_bare = [vals for k, vals in faces_doc.entries if k is None]
    if (
        len(faces_bare) != 1
        or len(faces_bare[0]) != 2
        or not isinstance(faces_bare[0][0], ff.Num)
        or not faces_bare[0][0].is_int
        or int(faces_bare[0][0].text) != _EXPECTED_FACES
        or not isinstance(faces_bare[0][1], ff.Seq)
        or faces_bare[0][1].kind != "("
        or len(faces_bare[0][1].items) != 2 * _EXPECTED_FACES
    ):
        return False, f"constant/polyMesh/faces must contain {_EXPECTED_FACES} faces"
    f_items = faces_bare[0][1].items
    for i in range(0, len(f_items), 2):
        cnt, verts = f_items[i], f_items[i + 1]
        if (
            not isinstance(cnt, ff.Num)
            or not cnt.is_int
            or int(cnt.text) != 4
            or not isinstance(verts, ff.Arr)
            or not verts.is_int
            or verts.data.shape != (4,)
            or int(verts.data.min()) < 0
            or int(verts.data.max()) >= _EXPECTED_POINTS
        ):
            return False, "constant/polyMesh/faces contains invalid face definition"

    # 4. boundary: 3 patches matching expected nFaces.
    bnd_doc, err = _read_bounded_foam(root, "constant/polyMesh/boundary")
    if bnd_doc is None:
        return False, err
    if _header_field(bnd_doc, "class") != "polyBoundaryMesh":
        return False, "constant/polyMesh/boundary expected class polyBoundaryMesh"
    bnd_bare = [vals for k, vals in bnd_doc.entries if k is None]
    if (
        len(bnd_bare) != 1
        or len(bnd_bare[0]) != 2
        or not isinstance(bnd_bare[0][0], ff.Num)
        or not bnd_bare[0][0].is_int
        or int(bnd_bare[0][0].text) != len(_EXPECTED_PATCHES)
        or not isinstance(bnd_bare[0][1], ff.Seq)
        or bnd_bare[0][1].kind != "("
        or len(bnd_bare[0][1].items) != 2 * len(_EXPECTED_PATCHES)
    ):
        return (
            False,
            "constant/polyMesh/boundary does not contain the 3 expected patches",
        )
    got_patches: dict[str, int] = {}
    b_items = bnd_bare[0][1].items
    for i in range(0, len(b_items), 2):
        pname, pdict = b_items[i], b_items[i + 1]
        if not isinstance(pdict, ff.Dict):
            return False, "constant/polyMesh/boundary patch entry is not a dictionary"
        nf = pdict.get("nFaces")
        if not nf or not isinstance(nf[0], ff.Num) or not nf[0].is_int:
            return False, f"constant/polyMesh/boundary patch {pname!r} missing nFaces"
        got_patches[str(pname)] = int(nf[0].text)
    if got_patches != _EXPECTED_PATCHES:
        return (
            False,
            f"constant/polyMesh/boundary expected {_EXPECTED_PATCHES}, got {got_patches}",
        )
    return True, ""


def _safe_copy_regular_case(
    src_root: str, dst_root: Path
) -> tuple[dict[str, str] | None, str]:
    """Copy only regular files from candidate case into `dst_root`, rejecting symlinks/specials."""
    if os.path.islink(src_root) or not os.path.isdir(src_root):
        return None, "case directory was removed or replaced by a link"
    copied: dict[str, str] = {}
    total_bytes = 0
    walk_errors: list[OSError] = []
    try:
        for dirpath, dirnames, filenames in os.walk(
            src_root, followlinks=False, onerror=walk_errors.append
        ):
            if walk_errors:
                return None, f"unreadable case directory: {walk_errors[0]}"
            dirnames.sort()
            for dname in dirnames:
                full_d = os.path.join(dirpath, dname)
                if os.path.islink(full_d):
                    return None, f"unexpected symlink directory {dname!r} in case"
            for fname in sorted(filenames):
                full_f = os.path.join(dirpath, fname)
                rel = os.path.relpath(full_f, src_root).replace(os.sep, "/")
                if any(re.fullmatch(p, rel) for p in R.LOGS):
                    continue
                st = os.lstat(full_f)
                if not stat.S_ISREG(st.st_mode):
                    return None, f"non-regular file {rel!r} written by blockMesh"
                if len(copied) >= _MAX_MESH_FILES:
                    return None, "blockMesh wrote too many files"
                total_bytes += st.st_size
                if total_bytes > _MAX_MESH_TOTAL_BYTES:
                    return None, "blockMesh output exceeds size limit"
                dst_f = dst_root / rel
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(full_f, dst_f)
                copied[rel] = rel
    except OSError as e:
        return None, f"failed to stage candidate mesh: {e}"
    return copied, ""


def _check_case_delta(
    run: R.Run,
    *,
    required_new: set[str],
    optional_new: frozenset[str] = frozenset(),
) -> tuple[bool, str]:
    """Verify unchanged inputs, zero unexpected additions/deletions, and regular new outputs."""
    if getattr(run, "fs_error", None):
        return False, f"filesystem error in case directory: {run.fs_error}"
    if os.path.islink(run.root) or not os.path.isdir(run.root):
        return False, "case directory was removed or replaced by a link"
    walk_errors: list[OSError] = []
    after = C.list_files(run.root, ignore=R.LOGS, onerror=walk_errors.append)
    if walk_errors:
        return False, f"unreadable case directory: {walk_errors[0]}"
    before = set(C.list_files(run.before, ignore=R.LOGS))
    after_set = set(after)
    removed = sorted(before - after_set)
    if removed:
        return False, f"input file(s) removed: {removed[:5]}"
    for rel in sorted(before):
        if not R._same(run.root, run.before, rel):
            return False, f"input file {rel!r} was modified"
    for rel in sorted(required_new):
        if rel not in after_set or not R._regular(run.root, rel):
            return False, f"expected regular output file {rel!r} missing"
    allowed_new = required_new | optional_new
    for rel in sorted(after_set - before):
        if rel not in allowed_new:
            return False, f"unexpected file written: {rel!r}"
        if not R._regular(run.root, rel):
            return False, f"output file {rel!r} is not a regular file"
    return True, ""


def _check_ordered_patterns(
    lines: list[str], patterns: tuple[tuple[str, str], ...]
) -> str | None:
    """Require each `(label, regex)` to match strictly later lines in order."""
    cursor = 0
    for label, pat in patterns:
        rx = re.compile(pat)
        found = None
        for idx in range(cursor, len(lines)):
            if rx.search(lines[idx]):
                found = idx
                break
        if found is None:
            return f"missing or out-of-order stdout diagnostic: {label}"
        cursor = found + 1
    return None


def _run_interactive_session(
    *,
    set_name: str,
    commands: bytes,
    sizes: tuple[int, int],
    expected_cells: set[int],
    meshed_input: dict[str, str],
    meshed_dir: Path,
    env: dict[str, str],
    uid: int | None,
    gid: int | None,
    work: Path,
    deadline: float | None,
) -> tuple[bool, str]:
    timeout, clamped = _clamped_timeout(deadline, f"setSet session ({set_name})")
    rec = R.Record(
        command={
            "root": "/tmp/stdin-case",
            "cwd": ".",
            "program": "setSet",
            "args": ["-noVTK"],
            "host": "verifier",
            "home": "/home/dev",
        },
        input=meshed_input,
        output={},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda rel: str(meshed_dir / rel),
        stdin=commands,
    )
    run = R.Run(
        rec,
        R.Limits(env=env, timeout=timeout, uid=uid, gid=gid),
        work_root=str(work),
    )
    try:
        if run.timed_out and clamped:
            raise EvaluationError(
                f"verifier deadline reached while running stdin setSet ({set_name})"
            )
        if run.timed_out or run.rc != 0:
            detail = (
                "timed out"
                if run.timed_out
                else f"exit {run.rc}: {run.err.decode('utf-8', 'replace').strip()[:200]}"
            )
            return False, f"setSet ({set_name}) failed: {detail}"
        err_lines = N.normalise(
            run.err.decode("utf-8", "replace"),
            case_dir=run.root,
            home=run.home,
            install=N.SUBMISSION_INSTALL,
        )
        if err_lines:
            return (
                False,
                f"setSet ({set_name}) wrote unexpected stderr: {err_lines[0]!r}",
            )
        out_lines = N.normalise(
            run.out.decode("utf-8", "replace"),
            case_dir=run.root,
            home=run.home,
            install=N.SUBMISSION_INSTALL,
        )
        set_rel = f"constant/polyMesh/sets/{set_name}"
        esc_rel = re.escape(set_rel)
        order_err = _check_ordered_patterns(
            out_lines,
            (
                ("prompt", re.escape(_PROMPT_LINE)),
                (
                    f"Writing {set_name} (size {sizes[0]})",
                    rf"Writing {re.escape(set_name)} \(size {sizes[0]}\) to \"?{esc_rel}\"?",
                ),
                (
                    f"Writing {set_name} (size {sizes[1]})",
                    rf"Writing {re.escape(set_name)} \(size {sizes[1]}\) to \"?{esc_rel}\"?",
                ),
                ("Quitting", r"\bQuitting\b"),
                ("End", r"^End$"),
            ),
        )
        if order_err:
            return False, f"setSet ({set_name}): {order_err}"
        delta_ok, delta_msg = _check_case_delta(
            run, required_new={set_rel}, optional_new=frozenset({".setSet"})
        )
        if not delta_ok:
            return False, f"setSet ({set_name}): {delta_msg}"
        return _verify_cellset_file(
            run.root,
            set_rel,
            expected_name=set_name,
            expected_cells=expected_cells,
        )
    finally:
        run.close()


def test_stdin(context: VerificationContext) -> CheckResult:
    """Run interactive setSet sessions over standard input and an EOF-only session.

    Args:
        context: Submission root, isolated worker UIDs, scratch directory, and deadline.
    Returns:
        CheckResult summarizing the interactive stdin and EOF checks.
    """
    slots = _worker_slots(context)
    uid, gid = slots[0]
    user = _worker_name(uid)
    env = {
        "PATH": f"{context.app}/bin:/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "USER": user,
        "LOGNAME": user,
        "PMIX_MCA_psec": "none",
    }

    with tempfile.TemporaryDirectory(
        prefix="stdin-stage-", dir=str(context.work)
    ) as stage_str:
        stage = Path(stage_str)
        base_case = stage / "base"
        (base_case / "system").mkdir(parents=True)
        (base_case / "constant").mkdir(parents=True)
        (base_case / "system" / "controlDict").write_text(_CONTROL_DICT)
        (base_case / "system" / "blockMeshDict").write_text(_BLOCK_MESH_DICT)

        def fail_both(msg: str) -> CheckResult:
            context.outcomes["stdin/setSet"] = {
                "stdin_session": (False, msg),
                "stdin_eof": (False, msg),
            }
            return CheckResult(
                "stdin",
                "failed",
                f"0 of {STDIN_CHECK_COUNT} stdin checks pass ({msg})",
                {"checks": float(STDIN_CHECK_COUNT), "checks_passed": 0.0},
            )

        # 1. Generate and strictly validate polyMesh with candidate blockMesh.
        timeout, clamped = _clamped_timeout(context.deadline, "blockMesh")
        bm_rec = R.Record(
            command={
                "root": "/tmp/stdin-case",
                "cwd": ".",
                "program": "blockMesh",
                "args": [],
                "host": "verifier",
                "home": "/home/dev",
            },
            input={
                "system/controlDict": "system/controlDict",
                "system/blockMeshDict": "system/blockMeshDict",
                "constant": None,
            },
            output={},
            removed=set(),
            exit=0,
            stdout="",
            stderr="",
            blob=lambda rel: str(base_case / rel),
            stdin=None,
        )
        bm_run = R.Run(
            bm_rec,
            R.Limits(env=env, timeout=timeout, uid=uid, gid=gid),
            work_root=str(context.work),
        )
        meshed_dir = stage / "meshed"
        try:
            if bm_run.timed_out and clamped:
                raise EvaluationError(
                    "verifier deadline reached while running stdin blockMesh"
                )
            if bm_run.timed_out or bm_run.rc != 0:
                detail = (
                    "timed out"
                    if bm_run.timed_out
                    else f"exit {bm_run.rc}: {bm_run.err.decode('utf-8', 'replace').strip()[:200]}"
                )
                return fail_both(f"blockMesh failed: {detail}")
            bm_err = N.normalise(
                bm_run.err.decode("utf-8", "replace"),
                case_dir=bm_run.root,
                home=bm_run.home,
                install=N.SUBMISSION_INSTALL,
            )
            if bm_err:
                return fail_both(f"blockMesh wrote unexpected stderr: {bm_err[0]!r}")
            for req_in in ("system/controlDict", "system/blockMeshDict"):
                if not R._same(bm_run.root, bm_run.before, req_in):
                    return fail_both(f"blockMesh modified or removed {req_in}")
            mesh_ok, mesh_msg = _verify_poly_mesh(bm_run.root)
            if not mesh_ok:
                return fail_both(f"invalid blockMesh output: {mesh_msg}")
            meshed_input, copy_err = _safe_copy_regular_case(bm_run.root, meshed_dir)
            if meshed_input is None:
                return fail_both(copy_err)
        finally:
            bm_run.close()

        # 2. Interactive setSet sessions driven by standard input (two distinct box sessions).
        sess_ok, sess_msg = True, ""
        for set_name, cmds, sizes, expected_cells in _STDIN_SESSIONS:
            ok, msg = _run_interactive_session(
                set_name=set_name,
                commands=cmds,
                sizes=sizes,
                expected_cells=expected_cells,
                meshed_input=meshed_input,
                meshed_dir=meshed_dir,
                env=env,
                uid=uid,
                gid=gid,
                work=context.work,
                deadline=context.deadline,
            )
            if not ok:
                sess_ok, sess_msg = False, msg
                break

        # 3. Separate EOF-only setSet session (DEVNULL stdin).
        timeout, clamped = _clamped_timeout(context.deadline, "setSet eof")
        eof_rec = R.Record(
            command={
                "root": "/tmp/stdin-case",
                "cwd": ".",
                "program": "setSet",
                "args": ["-noVTK"],
                "host": "verifier",
                "home": "/home/dev",
            },
            input=meshed_input,
            output={},
            removed=set(),
            exit=0,
            stdout="",
            stderr="",
            blob=lambda rel: str(meshed_dir / rel),
            stdin=None,
        )
        eof_run = R.Run(
            eof_rec,
            R.Limits(env=env, timeout=timeout, uid=uid, gid=gid),
            work_root=str(context.work),
        )
        try:
            if eof_run.timed_out and clamped:
                raise EvaluationError(
                    "verifier deadline reached while running stdin setSet eof"
                )
            if eof_run.timed_out or eof_run.rc != 0:
                detail = (
                    "timed out"
                    if eof_run.timed_out
                    else f"exit {eof_run.rc}: {eof_run.err.decode('utf-8', 'replace').strip()[:200]}"
                )
                eof_ok, eof_msg = False, f"setSet EOF run failed: {detail}"
            else:
                eof_err = N.normalise(
                    eof_run.err.decode("utf-8", "replace"),
                    case_dir=eof_run.root,
                    home=eof_run.home,
                    install=N.SUBMISSION_INSTALL,
                )
                eof_out = N.normalise(
                    eof_run.out.decode("utf-8", "replace"),
                    case_dir=eof_run.root,
                    home=eof_run.home,
                    install=N.SUBMISSION_INSTALL,
                )
                if eof_err:
                    eof_ok, eof_msg = (
                        False,
                        f"setSet EOF run wrote unexpected stderr: {eof_err[0]!r}",
                    )
                else:
                    order_err = _check_ordered_patterns(
                        eof_out,
                        (
                            ("prompt", re.escape(_PROMPT_LINE)),
                            ("End", r"^End$"),
                        ),
                    )
                    if order_err:
                        eof_ok, eof_msg = False, f"setSet EOF run: {order_err}"
                    elif any("Writing " in ln or "Quitting" in ln for ln in eof_out):
                        eof_ok, eof_msg = (
                            False,
                            "setSet EOF run printed unexpected set-write or quit diagnostics",
                        )
                    else:
                        eof_ok, eof_msg = _check_case_delta(eof_run, required_new=set())
        finally:
            eof_run.close()

    outcomes = {
        "stdin_session": (sess_ok, sess_msg),
        "stdin_eof": (eof_ok, eof_msg),
    }
    context.outcomes["stdin/setSet"] = outcomes
    passed = int(sess_ok) + int(eof_ok)
    status = "passed" if passed == STDIN_CHECK_COUNT else "failed"
    return CheckResult(
        "stdin",
        status,
        f"{passed} of {STDIN_CHECK_COUNT} stdin checks pass",
        {"checks": float(STDIN_CHECK_COUNT), "checks_passed": float(passed)},
    )
