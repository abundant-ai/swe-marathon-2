"""Interactive Godot Editor CUA rubric check (via repository cua-verifier)."""
from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import time

from ..contracts import CheckResult, EvaluationError, VerificationContext


def _kill_process_group(pgid: int) -> None:
    """Terminate and force-kill an entire CUA stage process group so detached children cannot leak."""
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 1.0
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


def test_gui_rubric(context: VerificationContext) -> CheckResult:
    stage = context.here / "cua/cua_stage.sh"
    if not stage.is_file():
        raise EvaluationError(f"missing CUA stage script: {stage}")
    ux_dir = context.output / "ux"
    eff_timeout = context.cua_timeout
    if context.overall_deadline is not None:
        rem = context.overall_deadline - time.monotonic()
        if rem <= 1.0:
            raise EvaluationError("verifier overall deadline exceeded before CUA stage")
        eff_timeout = min(eff_timeout, rem)
    proc = subprocess.Popen(
        ["bash", str(stage)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        _stdout, stderr = proc.communicate(timeout=eff_timeout)
        rc = proc.returncode
    except subprocess.TimeoutExpired as e:
        _kill_process_group(proc.pid)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        raise EvaluationError(f"CUA stage timed out after {eff_timeout:.1f}s") from e
    finally:
        _kill_process_group(proc.pid)

    context.report["cua_rc"] = rc
    if rc != 0:
        raise EvaluationError(f"CUA stage failed (exit {rc}): {stderr[-400:]}")
    reward_file = ux_dir / "reward.json"
    if not reward_file.is_file():
        raise EvaluationError("CUA stage succeeded without writing ux/reward.json")
    data = json.loads(reward_file.read_text())
    score = float(data["reward"])
    if not (math.isfinite(score) and 0.0 <= score <= 1.0):
        raise EvaluationError(f"invalid CUA reward value: {score!r}")
    return CheckResult(
        requirement="gui_rubric",
        status="passed",
        explanation=f"cua={score:.4f}",
        metrics={"cua": score},
    )
