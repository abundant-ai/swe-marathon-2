"""Deterministic interactive standard-input check using a trusted cavity mesh and setSet."""

from __future__ import annotations

import os
import socket
import tempfile
import time
from pathlib import Path

from .. import compare as C
from .. import foamfile as ff
from .. import normalise as N
from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, VerificationContext
from .test_recorded_runs import _worker_name, _worker_slots

# OpenFOAM setSet runs in ~0.05 s on this 25-cell mesh -> 10 s minimum budget per instruction.md.
STDIN_STEP_TIMEOUT = 10.0
STDIN_CHECK_COUNT = 2
_MAX_STDIN_FILE_BYTES = 1 << 20  # 1 MiB cap per candidate set file
_MAX_STDIN_TOKENS = 100_000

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

# Complete normalized OpenFOAM v2606 header emitted by `setSet -noVTK` on the 5x5x1 cavity mesh.
_SETSET_HEADER_LINES: tuple[str, ...] = (
    "Build  : v2606 OPENFOAM=2606 version=v2606",
    'Arch   : "LSB;label=32;scalar=64"',
    "Exec   : setSet -noVTK",
    "Host   : <host>",
    "I/O    : uncollated",
    "Case   : <case>",
    "nProcs : 1",
    "trapFpe: Floating point exception trapping enabled (FOAM_SIGFPE).",
    "memory pool : not available",
    "fileModificationChecking : Monitoring run-time modified files using timeStampMaster (fileModificationSkew 5, maxFileModificationPolls 20)",
    "",
    "--> FOAM Warning : allowSystemOperations : Allowing user-supplied system call operations.",
    "                   This can be a security risk if running untrusted cases",
    "                   through e.g. 'coded' on-the-fly-compilation functionality.",
    "",
    "// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //",
    "Create time",
    "",
    "Create polyMesh for time = 0",
    "",
    "Time:0  cells:25  faces:110  points:72  patches:3  bb:(0 0 0) (0.1 0.1 0.01)",
    "",
    "Time = 0",
    "    mesh not changed.",
    "Please type 'help', 'quit' or a set command after prompt.",
)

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
            "cellSet stdinSet new boxToCell (0 0 0) (0.04 0.04 0.01)",
            "cellSet stdinSet add boxToCell (0.04 0 0) (0.06 0.02 0.01)",
            "quit",
        ),
        (
            (
                "    Set:stdinSet  Size:0  Action:new",
                "    Adding cells with centre within boxes 1((0 0 0) (0.04 0.04 0.01))",
                '    Writing stdinSet (size 4) to "constant/polyMesh/sets/stdinSet"',
                "",
            ),
            (
                "    Set:stdinSet  Size:4  Action:add",
                "    Adding cells with centre within boxes 1((0.04 0 0) (0.06 0.02 0.01))",
                '    Writing stdinSet (size 5) to "constant/polyMesh/sets/stdinSet"',
                "",
            ),
            ("Quitting ...",),
        ),
        {0, 1, 2, 5, 6},
    ),
    (
        "upperSet",
        (
            "cellSet upperSet new boxToCell (0.04 0.04 0) (0.1 0.1 0.01)",
            "cellSet upperSet subset boxToCell (0.06 0.06 0) (0.1 0.1 0.01)",
            "quit",
        ),
        (
            (
                "    Set:upperSet  Size:0  Action:new",
                "    Adding cells with centre within boxes 1((0.04 0.04 0) (0.1 0.1 0.01))",
                '    Writing upperSet (size 9) to "constant/polyMesh/sets/upperSet"',
                "",
            ),
            (
                "    Set:upperSet  Size:9  Action:subset",
                "    Adding cells with centre within boxes 1((0.06 0.06 0) (0.1 0.1 0.01))",
                '    Writing upperSet (size 4) to "constant/polyMesh/sets/upperSet"',
                "",
            ),
            ("Quitting ...",),
        ),
        {18, 19, 23, 24},
    ),
)


def _build_trusted_cavity_mesh() -> dict[str, str]:
    """Generate the exact canonical 5x5x1 OpenFOAM cavity polyMesh on [0,0.1]x[0,0.1]x[0,0.01]."""
    nx, ny = 5, 5

    def vid(i: int, j: int, k: int) -> int:
        return i + (nx + 1) * j + (nx + 1) * (ny + 1) * k

    def cid(i: int, j: int) -> int:
        return i + nx * j

    pts = [
        f"({i * 0.02:.2g} {j * 0.02:.2g} {k * 0.01:.2g})"
        for k in range(2)
        for j in range(ny + 1)
        for i in range(nx + 1)
    ]

    # Internal faces in exact upper-triangular (owner, neighbour) order, normals owner -> neighbour.
    internal: list[tuple[int, int, tuple[int, int, int, int]]] = []
    for j in range(ny):
        for i in range(nx):
            own = cid(i, j)
            if i + 1 < nx:
                nei = cid(i + 1, j)
                face = (
                    vid(i + 1, j, 0),
                    vid(i + 1, j + 1, 0),
                    vid(i + 1, j + 1, 1),
                    vid(i + 1, j, 1),
                )
                internal.append((own, nei, face))
            if j + 1 < ny:
                nei = cid(i, j + 1)
                face = (
                    vid(i, j + 1, 0),
                    vid(i, j + 1, 1),
                    vid(i + 1, j + 1, 1),
                    vid(i + 1, j + 1, 0),
                )
                internal.append((own, nei, face))
    internal.sort(key=lambda x: (x[0], x[1]))

    # Boundary faces with outward normals, matching blockMeshDict patches.
    moving_wall = [
        (
            cid(i, ny - 1),
            (vid(i, ny, 0), vid(i, ny, 1), vid(i + 1, ny, 1), vid(i + 1, ny, 0)),
        )
        for i in range(nx)
    ]
    fixed_walls = (
        [
            (
                cid(0, j),
                (vid(0, j, 0), vid(0, j, 1), vid(0, j + 1, 1), vid(0, j + 1, 0)),
            )
            for j in range(ny)
        ]
        + [
            (
                cid(nx - 1, j),
                (vid(nx, j, 0), vid(nx, j + 1, 0), vid(nx, j + 1, 1), vid(nx, j, 1)),
            )
            for j in range(ny)
        ]
        + [
            (
                cid(i, 0),
                (vid(i, 0, 0), vid(i + 1, 0, 0), vid(i + 1, 0, 1), vid(i, 0, 1)),
            )
            for i in range(nx)
        ]
    )
    front_and_back = [
        (
            cid(i, j),
            (vid(i, j, 0), vid(i, j + 1, 0), vid(i + 1, j + 1, 0), vid(i + 1, j, 0)),
        )
        for j in range(ny)
        for i in range(nx)
    ] + [
        (
            cid(i, j),
            (vid(i, j, 1), vid(i + 1, j, 1), vid(i + 1, j + 1, 1), vid(i, j + 1, 1)),
        )
        for j in range(ny)
        for i in range(nx)
    ]

    faces = (
        [f for _, _, f in internal]
        + [f for _, f in moving_wall]
        + [f for _, f in fixed_walls]
        + [f for _, f in front_and_back]
    )
    owners = (
        [o for o, _, _ in internal]
        + [o for o, _ in moving_wall]
        + [o for o, _ in fixed_walls]
        + [o for o, _ in front_and_back]
    )
    neighbours = [n for _, n, _ in internal]
    note = f"nPoints:{len(pts)} nCells:{nx * ny} nFaces:{len(faces)} nInternalFaces:{len(neighbours)}"

    def hdr(cls: str, obj: str, extra: str = "") -> str:
        return (
            "FoamFile\n{\n"
            "    version     2.0;\n"
            "    format      ascii;\n"
            f"    class       {cls};\n"
            f"{extra}"
            '    location    "constant/polyMesh";\n'
            f"    object      {obj};\n"
            "}\n"
        )

    points_txt = (
        hdr("vectorField", "points") + f"{len(pts)}\n(\n" + "\n".join(pts) + "\n)\n"
    )
    faces_txt = (
        hdr("faceList", "faces")
        + f"{len(faces)}\n(\n"
        + "\n".join(f"4({a} {b} {c} {d})" for a, b, c, d in faces)
        + "\n)\n"
    )
    owner_txt = (
        hdr("labelList", "owner", f'    note        "{note}";\n')
        + f"{len(owners)}\n(\n"
        + "\n".join(str(x) for x in owners)
        + "\n)\n"
    )
    neighbour_txt = (
        hdr("labelList", "neighbour", f'    note        "{note}";\n')
        + f"{len(neighbours)}\n(\n"
        + "\n".join(str(x) for x in neighbours)
        + "\n)\n"
    )
    s_mw = len(internal)
    s_fw = s_mw + len(moving_wall)
    s_fb = s_fw + len(fixed_walls)
    boundary_txt = (
        hdr("polyBoundaryMesh", "boundary")
        + "3\n(\n"
        + f"    movingWall\n    {{\n        type            wall;\n        inGroups        1(wall);\n        nFaces          {len(moving_wall)};\n        startFace       {s_mw};\n    }}\n"
        + f"    fixedWalls\n    {{\n        type            wall;\n        inGroups        1(wall);\n        nFaces          {len(fixed_walls)};\n        startFace       {s_fw};\n    }}\n"
        + f"    frontAndBack\n    {{\n        type            empty;\n        inGroups        1(empty);\n        nFaces          {len(front_and_back)};\n        startFace       {s_fb};\n    }}\n"
        + ")\n"
    )
    return {
        "system/controlDict": _CONTROL_DICT,
        "system/blockMeshDict": _BLOCK_MESH_DICT,
        "constant/polyMesh/points": points_txt,
        "constant/polyMesh/faces": faces_txt,
        "constant/polyMesh/owner": owner_txt,
        "constant/polyMesh/neighbour": neighbour_txt,
        "constant/polyMesh/boundary": boundary_txt,
    }


def _session_expected_transcripts(
    commands: tuple[str, ...], blocks: tuple[tuple[str, ...], ...]
) -> tuple[list[str], ...]:
    """Build exact complete normalized stdout transcripts for OpenFOAM's readline and cin paths."""
    header = list(_SETSET_HEADER_LINES)
    # 1. GNU readline non-TTY echo mode (`readline><cmd>` on its own line before command output).
    rl_echo = list(header)
    for cmd, blk in zip(commands, blocks, strict=True):
        rl_echo.append(f"readline>{cmd}")
        rl_echo.extend(blk)
    rl_echo.append("End")

    # 2. GNU readline no-echo mode (`readline>` prefix on first output line of each command).
    rl_plain = list(header)
    for blk in blocks:
        rl_plain.append(f"readline>{blk[0]}")
        rl_plain.extend(blk[1:])
    rl_plain.append("End")

    # 3. Standard C++ cin fallback (`Command>` prefix on first output line of each command).
    cin_plain = list(header)
    for blk in blocks:
        cin_plain.append(f"Command>{blk[0]}")
        cin_plain.extend(blk[1:])
    cin_plain.append("End")

    return (rl_echo, rl_plain, cin_plain)


def _eof_expected_transcripts() -> tuple[list[str], ...]:
    """Build exact complete normalized stdout transcripts for EOF-only `setSet -noVTK`."""
    header = list(_SETSET_HEADER_LINES)
    return (
        [*header, "readline>End"],
        [*header, "readline>", "End"],
        [*header, "Command>End of cin", "End"],
    )


def _match_any_transcript(
    actual_lines: list[str], expected_variants: tuple[list[str], ...]
) -> tuple[bool, str]:
    first_err = ""
    for exp in expected_variants:
        res = C.compare_lines(exp, actual_lines, prefix="stdout ")
        if res.ok:
            return True, ""
        if not first_err and res.mismatches:
            first_err = res.mismatches[0]
    return False, first_err or "stdout transcript mismatch"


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
    try:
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
    except Exception as e:  # noqa: BLE001 - Never abort aggregate grading on candidate output.
        return False, f"{rel} validation failed: {type(e).__name__}: {e}"
    return True, ""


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


def _run_interactive_session(
    *,
    set_name: str,
    commands: tuple[str, ...],
    blocks: tuple[tuple[str, ...], ...],
    expected_cells: set[int],
    case_input: dict[str, str | None],
    case_dir: Path,
    env: dict[str, str],
    uid: int | None,
    gid: int | None,
    work: Path,
    deadline: float | None,
) -> tuple[bool, str]:
    timeout, clamped = _clamped_timeout(deadline, f"setSet session ({set_name})")
    stdin_bytes = ("\n".join(commands) + "\n").encode("utf-8")
    rec = R.Record(
        command={
            "root": "/tmp/stdin-case",
            "cwd": ".",
            "program": "setSet",
            "args": ["-noVTK"],
            "host": "verifier",
            "home": "/home/dev",
        },
        input=case_input,
        output={},
        removed=set(),
        exit=0,
        stdout="",
        stderr="",
        blob=lambda rel: str(case_dir / rel),
        stdin=stdin_bytes,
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
        host = socket.gethostname()
        err_lines = N.normalise(
            run.err.decode("utf-8", "replace"),
            case_dir=run.root,
            host=host,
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
            host=host,
            home=run.home,
            install=N.SUBMISSION_INSTALL,
        )
        tx_ok, tx_msg = _match_any_transcript(
            out_lines, _session_expected_transcripts(commands, blocks)
        )
        if not tx_ok:
            return False, f"setSet ({set_name}): {tx_msg}"
        set_rel = f"constant/polyMesh/sets/{set_name}"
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
    """Run interactive setSet sessions over standard input and an EOF-only session
    against a trusted canonical 5x5x1 cavity polyMesh fixture.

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
        case_dir = Path(stage_str) / "case"
        mesh_files = _build_trusted_cavity_mesh()
        case_input: dict[str, str | None] = {"0": None}
        for rel, content in mesh_files.items():
            full = case_dir / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content)
            case_input[rel] = rel

        # 1. Interactive setSet sessions driven by standard input (two distinct box sessions).
        sess_ok, sess_msg = True, ""
        for set_name, cmds, blocks, expected_cells in _STDIN_SESSIONS:
            ok, msg = _run_interactive_session(
                set_name=set_name,
                commands=cmds,
                blocks=blocks,
                expected_cells=expected_cells,
                case_input=case_input,
                case_dir=case_dir,
                env=env,
                uid=uid,
                gid=gid,
                work=context.work,
                deadline=context.deadline,
            )
            if not ok:
                sess_ok, sess_msg = False, msg
                break

        # 2. Separate EOF-only setSet session (DEVNULL stdin).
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
            input=case_input,
            output={},
            removed=set(),
            exit=0,
            stdout="",
            stderr="",
            blob=lambda rel: str(case_dir / rel),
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
                host = socket.gethostname()
                eof_err = N.normalise(
                    eof_run.err.decode("utf-8", "replace"),
                    case_dir=eof_run.root,
                    host=host,
                    home=eof_run.home,
                    install=N.SUBMISSION_INSTALL,
                )
                eof_out = N.normalise(
                    eof_run.out.decode("utf-8", "replace"),
                    case_dir=eof_run.root,
                    host=host,
                    home=eof_run.home,
                    install=N.SUBMISSION_INSTALL,
                )
                if eof_err:
                    eof_ok, eof_msg = (
                        False,
                        f"setSet EOF run wrote unexpected stderr: {eof_err[0]!r}",
                    )
                else:
                    tx_ok, tx_msg = _match_any_transcript(
                        eof_out, _eof_expected_transcripts()
                    )
                    if not tx_ok:
                        eof_ok, eof_msg = False, f"setSet EOF run: {tx_msg}"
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
