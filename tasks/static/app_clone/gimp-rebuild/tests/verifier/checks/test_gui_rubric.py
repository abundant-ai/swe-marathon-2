"""Side-by-side desktop GUI CUA rubric stage for gimp-rebuild."""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import clean_user_temp, kill_user


def _cleanup_cua_helpers(pgid: int | None, uid: int) -> None:
    """Terminate the entire CUA stage process group plus any detached desktop helpers."""
    if pgid is not None:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if os.geteuid() == 0:
        kill_user(uid)
        kill_user(10002)
        clean_user_temp(uid)
        clean_user_temp(10002)
    for pattern in (
        "^Xvfb :1",
        "^Xephyr :2",
        "startxfce4",
        "xfwm4",
        "xrestop",
        "^/opt/gimp-gold/bin/gimp",
    ):
        subprocess.run(
            ["pkill", "-KILL", "-f", pattern], check=False, capture_output=True
        )


def test_gui_rubric(context: VerificationContext) -> CheckResult:
    """Run tests/cua/cua_stage.sh in a dedicated process group and parse the CUA result."""
    stage = context.here / "cua" / "cua_stage.sh"
    if not stage.is_file():
        raise EvaluationError(f"missing CUA stage script: {stage}")

    env = os.environ.copy()
    env["HOME"] = "/root"
    env["TMPDIR"] = str(context.run / "tmp")
    (context.run / "tmp").mkdir(parents=True, exist_ok=True)
    os.chmod(context.run / "tmp", 0o700)
    if env.get("GIMP_CUA_API_KEY") and not env.get("ANTHROPIC_API_KEY"):
        env["ANTHROPIC_API_KEY"] = env["GIMP_CUA_API_KEY"]

    proc: subprocess.Popen | None = None
    pgid: int | None = None
    stdout_text = ""
    stderr_text = ""
    rc = -1
    try:
        proc = subprocess.Popen(
            ["bash", str(stage)],
            cwd=str(context.here),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        pgid = proc.pid
        try:
            stdout_text, stderr_text = proc.communicate(timeout=context.cua_timeout)
            rc = proc.returncode
        except subprocess.TimeoutExpired as exc:
            _cleanup_cua_helpers(pgid, context.uid)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise EvaluationError(
                f"CUA stage timed out after {context.cua_timeout:.0f}s"
            ) from exc
    finally:
        _cleanup_cua_helpers(pgid, context.uid)
        if proc is not None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    ux_dir = context.output / "ux"
    reward_path = ux_dir / "reward.json"
    details_path = ux_dir / "reward-details.json"
    error_path = ux_dir / "cua_error.json"
    if error_path.is_file():
        raise EvaluationError(
            f"CUA infrastructure error: {error_path.read_text(encoding='utf-8')[:800]}"
        )
    if rc != 0 or not reward_path.is_file():
        tail = (stderr_text or stdout_text)[-800:]
        raise EvaluationError(
            f"CUA stage failed (rc={rc}, reward_exists={reward_path.is_file()}): {tail}"
        )

    try:
        reward_data = json.loads(reward_path.read_text(encoding="utf-8"))
        score = float(reward_data["reward"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EvaluationError(f"unreadable CUA reward.json: {exc}") from exc
    if not (math.isfinite(score) and 0.0 <= score <= 1.0):
        raise EvaluationError(f"CUA reward out of [0, 1] range: {score!r}")

    verdicts: dict[str, str] = {}
    details: dict = {}
    if details_path.is_file():
        try:
            details = json.loads(details_path.read_text(encoding="utf-8"))
            for v in details.get("verdicts", ()):
                verdicts[v["criterion_id"]] = str(v["status"]).upper()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EvaluationError(f"unreadable CUA reward-details.json: {exc}") from exc

    context.report["cua"] = {
        "score": score,
        "voided": reward_data.get("voided"),
        "verdicts": verdicts,
        "explorer_model": details.get("explorer_model_resolved")
        or details.get("explorer_model"),
        "judge_model": details.get("judge_model_resolved")
        or details.get("judge_model"),
        "params": details.get("params"),
    }
    counts = {
        s: sum(v == s for v in verdicts.values()) for s in ("PASS", "PARTIAL", "FAIL")
    }
    explanation = (
        f"rubric score {score:.4f} ({counts['PASS']} PASS, {counts['PARTIAL']} PARTIAL, "
        f"{counts['FAIL']} FAIL)"
        + (f"; voided: {reward_data['voided']}" if reward_data.get("voided") else "")
    )
    return CheckResult(
        requirement="gui_rubric",
        status="passed" if score == 1.0 else "failed",
        explanation=explanation,
        metrics={"cua": score},
    )
