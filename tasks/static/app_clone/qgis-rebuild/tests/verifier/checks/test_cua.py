"""CUA desktop GUI verification stage: invokes tests/cua/cua_stage.sh with root-owned
HOME/TMPDIR/cwd and validates the resulting /logs/verifier/ux/reward.json."""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import time
from pathlib import Path

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..limits import clean_user_temp, kill_user

CUA_STAGE_TIMEOUT_CAP = 6 * 3600
STAGE_PIDS_FILE = Path("/cua/x/stage.pids")
HX_WORKER_UID = 10100


def _terminate_process_group(pgid: int, grace: float = 3.0) -> None:
    """Send SIGTERM then SIGKILL to a process group with a bounded wait."""
    if pgid <= 0:
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except OSError:
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


def _cleanup_stage_descendants(is_root: bool, sub_uid: int) -> None:
    """Terminate any detached display servers and stage-owned processes."""
    if STAGE_PIDS_FILE.is_file():
        try:
            tokens = STAGE_PIDS_FILE.read_text(encoding="utf-8", errors="ignore").split()
        except OSError:
            tokens = []
        pids = [int(t) for t in tokens if t.isdigit() and int(t) > 1]
        for pid in pids:
            for target_fn in (os.killpg, os.kill):
                try:
                    target_fn(pid, signal.SIGTERM)
                except OSError:
                    pass
        if pids:
            time.sleep(0.3)
        for pid in pids:
            for target_fn in (os.killpg, os.kill):
                try:
                    target_fn(pid, signal.SIGKILL)
                except OSError:
                    pass
    if is_root:
        for pat in (
            "^(/usr/bin/)?Xephyr :[23]",
            "^(/usr/bin/)?openbox",
            "^(/usr/bin/)?Xvfb :1 ",
            "^/opt/gold/bin/qgis",
            "^/usr/bin/qgis(\\.bin)?",
        ):
            subprocess.run(["pkill", "-KILL", "-f", pat], check=False)
        for u in (sub_uid, HX_WORKER_UID):
            try:
                kill_user(u)
            except Exception:
                pass
            clean_user_temp(u)


def test_cua(context: VerificationContext) -> CheckResult:
    """Execute side-by-side Qt desktop CUA sessions and record the continuous CUA score."""
    if not context.run_cua:
        return CheckResult("cua", "skipped", "CUA disabled by QGIS_CUA=off")

    cua_script = Path(__file__).resolve().parents[2] / "cua" / "cua_stage.sh"
    if not cua_script.is_file():
        raise EvaluationError(f"missing CUA stage script: {cua_script}")

    remaining = context.deadline - time.monotonic()
    if remaining <= 60.0:
        raise EvaluationError("verifier deadline exhausted before CUA stage started")
    timeout = int(min(CUA_STAGE_TIMEOUT_CAP, remaining))

    is_root = os.geteuid() == 0
    if is_root:
        root_tmp = Path("/var/lib/qgis-grade/tmp")
        root_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root_tmp, 0o700)
    else:
        root_tmp = context.work / "cua-tmp"
        root_tmp.mkdir(parents=True, exist_ok=True, mode=0o700)

    env = dict(os.environ)
    if is_root:
        env["HOME"] = "/root"
    env["TMPDIR"] = str(root_tmp)
    env["LC_ALL"] = "C.UTF-8"
    env["LANG"] = "C.UTF-8"

    # AUD-03: remove any stale CUA reward from a reused output directory before launching stage.
    reward_path = context.output / "ux" / "reward.json"
    reward_path.unlink(missing_ok=True)

    log_path = context.output / "cua.log"
    stage_cwd = "/tests" if os.path.isdir("/tests") else str(cua_script.parent)
    proc: subprocess.Popen[bytes] | None = None
    rc: int | None = None
    try:
        with log_path.open("wb") as log_f:
            proc = subprocess.Popen(
                ["bash", str(cua_script)],
                cwd=stage_cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log_f,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                _terminate_process_group(proc.pid)
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                raise EvaluationError(f"CUA stage timed out after {timeout}s") from exc
    finally:
        if proc is not None:
            _terminate_process_group(proc.pid, grace=1.0)
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        _cleanup_stage_descendants(is_root, context.uid)

    if rc != 0:
        raise EvaluationError(f"CUA stage failed with exit {rc}; see cua.log")

    reward_path = context.output / "ux" / "reward.json"
    if not reward_path.is_file():
        raise EvaluationError("CUA stage exited 0 but did not write ux/reward.json")

    try:
        payload = json.loads(reward_path.read_text(encoding="utf-8"))
        score = float(payload["reward"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError(f"invalid CUA ux/reward.json: {exc}") from exc

    if not math.isfinite(score) or not (0.0 <= score <= 1.0):
        raise EvaluationError(f"CUA reward out of [0, 1]: {score!r}")

    context.cua_score = score
    passed = score >= 1.0 - 1e-9
    return CheckResult(
        requirement="cua",
        status="passed" if passed else "failed",
        explanation=f"CUA desktop GUI rubric score={score:.4f}",
        metrics={"cua": score},
    )
