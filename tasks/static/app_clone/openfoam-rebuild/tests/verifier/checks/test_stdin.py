"""Deterministic interactive standard-input check using blockMesh and setSet."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path

from .. import compare as C
from .. import foamfile as ff
from .. import recorded as R
from ..contracts import CheckResult, EvaluationError, VerificationContext
from .test_recorded_runs import _worker_name, _worker_slots

STDIN_STEP_TIMEOUT = 60.0
STDIN_CHECK_COUNT = 2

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
# (0 0 0)..(0.04 0.04 0.01) selects i in {0, 1}, j in {0, 1} -> {0, 1, 5, 6} (4 cells).
# Adding (0.04 0 0)..(0.06 0.02 0.01) adds i = 2, j = 0 -> cell 2 -> {0, 1, 2, 5, 6} (5 cells).
_STDIN_COMMANDS = (
    b"cellSet stdinSet new boxToCell (0 0 0) (0.04 0.04 0.01)\n"
    b"cellSet stdinSet add boxToCell (0.04 0 0) (0.06 0.02 0.01)\n"
    b"quit\n"
)
_EXPECTED_CELLS = {0, 1, 2, 5, 6}
_SET_REL = "constant/polyMesh/sets/stdinSet"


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


def _verify_cellset_file(root: str, rel: str) -> tuple[bool, str]:
    if not R._regular(root, rel):
        return False, f"{rel} missing or not a regular file"
    full = os.path.join(root, rel)
    try:
        doc = ff.read(full)
    except (OSError, ff.ParseError, ValueError) as e:
        return False, f"{rel} is not a valid OpenFOAM file: {e}"
    hdr_val = doc.get("FoamFile")
    if (
        not isinstance(hdr_val, list)
        or not hdr_val
        or not isinstance(hdr_val[0], ff.Dict)
    ):
        return False, f"{rel} missing FoamFile header"
    hdr = hdr_val[0]
    cls_val = hdr.get("class")
    obj_val = hdr.get("object")
    if not cls_val or str(cls_val[0]) != "cellSet":
        return False, f"{rel} expected class cellSet, got {cls_val!r}"
    if not obj_val or str(obj_val[0]) != "stdinSet":
        return False, f"{rel} expected object stdinSet, got {obj_val!r}"
    labels = C._extract_label_list(doc)
    if labels is None:
        return False, f"{rel} does not contain a valid integer label list"
    got = [int(x) for x in labels]
    if len(got) != len(_EXPECTED_CELLS) or set(got) != _EXPECTED_CELLS:
        return (
            False,
            f"{rel} expected cells {sorted(_EXPECTED_CELLS)}, got {sorted(got)[:10]} (len {len(got)})",
        )
    return True, ""


def _snapshot_regular_files(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in C.list_files(str(root)):
        full = root / rel
        if not full.is_symlink() and full.is_file():
            out[rel] = rel
    return out


def test_stdin(context: VerificationContext) -> CheckResult:
    """Run an interactive setSet session over standard input and an EOF-only session.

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

        # 1. Generate polyMesh with candidate blockMesh.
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
                msg = f"blockMesh failed: {detail}"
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
            poly_points = os.path.join(bm_run.root, "constant/polyMesh/points")
            if not R._regular(
                bm_run.root, "constant/polyMesh/points"
            ) or not os.path.isfile(poly_points):
                msg = "blockMesh did not produce constant/polyMesh/points"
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
            shutil.copytree(bm_run.root, meshed_dir, symlinks=True)
        finally:
            bm_run.close()

        meshed_input = _snapshot_regular_files(meshed_dir)

        # 2. Interactive setSet session driven by standard input.
        timeout, clamped = _clamped_timeout(context.deadline, "setSet session")
        sess_rec = R.Record(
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
            stdin=_STDIN_COMMANDS,
        )
        sess_run = R.Run(
            sess_rec,
            R.Limits(env=env, timeout=timeout, uid=uid, gid=gid),
            work_root=str(context.work),
        )
        try:
            if sess_run.timed_out and clamped:
                raise EvaluationError(
                    "verifier deadline reached while running stdin setSet session"
                )
            if sess_run.timed_out or sess_run.rc != 0:
                detail = (
                    "timed out"
                    if sess_run.timed_out
                    else f"exit {sess_run.rc}: {sess_run.err.decode('utf-8', 'replace').strip()[:200]}"
                )
                sess_ok, sess_msg = False, f"setSet stdin session failed: {detail}"
            else:
                stdout_text = sess_run.out.decode("utf-8", "replace")
                required_diag = (
                    "Writing stdinSet (size 4)",
                    "Writing stdinSet (size 5)",
                    _SET_REL,
                    "Quitting",
                )
                missing_diag = [d for d in required_diag if d not in stdout_text]
                if missing_diag:
                    sess_ok = False
                    sess_msg = (
                        f"missing expected stdin diagnostics: {missing_diag[0]!r}"
                    )
                else:
                    sess_ok, sess_msg = _verify_cellset_file(sess_run.root, _SET_REL)
        finally:
            sess_run.close()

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
                eof_out = eof_run.out.decode("utf-8", "replace")
                if "End" not in eof_out:
                    eof_ok, eof_msg = False, "setSet EOF run missing 'End' diagnostic"
                elif os.path.lexists(os.path.join(eof_run.root, _SET_REL)):
                    eof_ok, eof_msg = (
                        False,
                        f"setSet EOF run unexpectedly created {_SET_REL}",
                    )
                else:
                    eof_ok, eof_msg = True, ""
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
