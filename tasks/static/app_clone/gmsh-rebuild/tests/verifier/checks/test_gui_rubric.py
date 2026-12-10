"""The computer-use rubric: an explorer drives the submission's GUI beside the real Gmsh's and a judge
scores 24 comparative criteria on models built for the trial (cua/cua_stage.sh, which runs the
repository's shared CUA verifier). Metric: the weighted rubric score."""
from __future__ import annotations

import json
import subprocess

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import kill_user, reset_shared_paths


def test_gui_rubric(context: VerificationContext) -> CheckResult:
    reset_shared_paths(context.run, context.uid)
    try:
        p = subprocess.run(["bash", str(context.here / "cua/cua_stage.sh")], timeout=context.cua_timeout)
    except subprocess.TimeoutExpired:
        raise EvaluationError("CUA stage timed out")
    finally:
        kill_user(context.uid)
    if p.returncode != 0:
        raise EvaluationError("CUA grader failed")
    ux = context.output / "ux"
    verdicts = {}
    try:
        details = json.load(open(ux / "reward-details.json"))
        for v in details["verdicts"]:
            verdicts[v["criterion_id"]] = v["status"].upper()
            print(f"[cua] {v['criterion_id']}: {v['status'].upper()} ({v['failure_source']}) - {v['reason']}", flush=True)
        reward = json.load(open(ux / "reward.json"))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise EvaluationError(f"CUA stage left no readable result: {e}")
    score = float(reward["reward"])
    if not 0.0 <= score <= 1.0:
        raise EvaluationError(f"CUA reward out of range: {score}")
    context.report["cua"] = {
        "score": score,
        "voided": reward.get("voided"),
        "verdicts": verdicts,
        "explorer_model": details.get("explorer_model_resolved") or details.get("explorer_model"),
        "judge_model": details.get("judge_model_resolved") or details.get("judge_model"),
        "provenance": details.get("provenance"),
        "params": details.get("params"),
    }
    counts = {s: sum(v == s for v in verdicts.values()) for s in ("PASS", "PARTIAL", "FAIL")}
    text = (f"rubric score {score:.4f} ({counts['PASS']} PASS, {counts['PARTIAL']} PARTIAL, {counts['FAIL']} FAIL)"
            + (f"; voided: {reward['voided']}" if reward.get("voided") else ""))
    return CheckResult("gui_rubric", "passed" if score == 1.0 else "failed", text, {"cua": score})
