"""Side-by-side CUA rubric check (TUI + embedded Web UI) for opencode-rebuild."""
from __future__ import annotations

import json
import os
import subprocess

from ..contracts import CheckResult, EvaluationError, VerificationContext


def test_gui_rubric(context: VerificationContext) -> CheckResult:
    """Invoke tests/cua/cua_stage.sh to grade interactive TUI and Web UI parity via cua-verifier.

    Args:
        context: VerificationContext pointing to /tests/cua/cua_stage.sh and /logs/verifier.

    Returns:
        CheckResult containing the weighted CUA score in [0.0, 1.0].

    Raises:
        EvaluationError: If the CUA stage crashes, times out, or fails to produce a valid summary.
    """
    stage = context.here / "cua" / "cua_stage.sh"
    if not stage.is_file():
        raise EvaluationError(f"missing CUA stage script: {stage}")

    env = os.environ.copy()
    if env.get("OPENCODE_CUA_API_KEY") and not env.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = env["OPENCODE_CUA_API_KEY"]

    try:
        proc = subprocess.run(
            ["bash", str(stage)],
            env=env,
            capture_output=True,
            text=True,
            timeout=context.cua_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise EvaluationError(f"CUA stage timed out after {context.cua_timeout}s") from exc

    ux_dir = context.output / "ux"
    reward_path = ux_dir / "reward.json"
    details_path = ux_dir / "reward-details.json"
    error_path = ux_dir / "cua_error.json"
    if error_path.is_file():
        raise EvaluationError(f"CUA runtime infrastructure error: {error_path.read_text(encoding='utf-8')[:800]}")
    if proc.returncode != 0 or not reward_path.is_file():
        raise EvaluationError(
            f"CUA stage failed (rc={proc.returncode}, reward_exists={reward_path.is_file()}): "
            f"{(proc.stderr or proc.stdout)[-800:]}"
        )

    reward_data = json.loads(reward_path.read_text(encoding="utf-8"))
    if "reward" not in reward_data:
        raise EvaluationError(f"CUA reward.json missing 'reward' key: {reward_data}")
    cua_score = float(reward_data["reward"])
    if not (0.0 <= cua_score <= 1.0):
        raise EvaluationError(f"CUA reward out of [0, 1] range: {cua_score}")

    details = json.loads(details_path.read_text(encoding="utf-8")) if details_path.is_file() else reward_data
    context.report["cua"] = details
    return CheckResult(
        requirement="gui_rubric",
        status="passed" if cua_score > 0.0 else "failed",
        explanation=f"cua={cua_score:.4f} via cua-verifier",
        metrics={"cua": cua_score},
    )
