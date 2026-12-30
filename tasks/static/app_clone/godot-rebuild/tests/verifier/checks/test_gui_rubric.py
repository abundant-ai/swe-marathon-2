"""Interactive Godot Editor CUA rubric check (via repository cua-verifier)."""
from __future__ import annotations

import json
import math
import subprocess

from ..contracts import CheckResult, EvaluationError, VerificationContext


def test_gui_rubric(context: VerificationContext) -> CheckResult:
    stage = context.here / "cua/cua_stage.sh"
    if not stage.is_file():
        raise EvaluationError(f"missing CUA stage script: {stage}")
    ux_dir = context.output / "ux"
    try:
        r = subprocess.run(
            ["bash", str(stage)],
            timeout=context.cua_timeout,
            capture_output=True,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise EvaluationError(f"CUA stage timed out after {context.cua_timeout}s") from e

    context.report["cua_rc"] = r.returncode
    if r.returncode != 0:
        raise EvaluationError(f"CUA stage failed (exit {r.returncode}): {r.stderr[-400:]}")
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
