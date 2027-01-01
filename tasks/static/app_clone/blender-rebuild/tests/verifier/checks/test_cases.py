"""Deterministic case check: live-gold A/B + submission grading across all families."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import kill_user, netns_works, reset_shared_paths, run_stage_supervised


def test_cases(context: VerificationContext) -> CheckResult:
    reset_shared_paths(context.run, context.uid)
    out = context.run / "grade"
    v = context.here / "verifier"
    cmd = [
        sys.executable,
        str(v / "grade.py"),
        str(context.data / "cases"),
        str(context.data / "upstream_src"),
        str(context.data / "testdata"),
        str(out),
        "--cand",
        str(context.app),
        "--gold",
        str(context.gold),
        "--uid",
        str(context.uid),
        "--jobs",
        str(min(8, context.workers)),
        "--excluded",
        str(v / "data/excluded.json"),
        *(["--netns"] if netns_works(context.uid) else []),
    ]
    log = context.output / "grade.log"
    try:
        with log.open("w") as f:
            p = run_stage_supervised(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=context.grade_timeout)
    except subprocess.TimeoutExpired as e:
        raise EvaluationError("grade.py timed out") from e
    finally:
        kill_user(context.uid)
    print(log.read_text()[-6000:], flush=True)
    if p.returncode != 0:
        raise EvaluationError(f"grade.py failed (exit {p.returncode}); see grade.log")
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    shutil.copy(out / "results.jsonl", context.output / "results.jsonl")
    if (out / "diffs.txt").is_file():
        shutil.copy(out / "diffs.txt", context.output / "diffs.txt")
    shutil.rmtree(context.run, ignore_errors=True)
    reset_shared_paths(context.run, context.uid)

    context.report["grade"] = summary
    score = float(summary["score"])
    fams = summary["families"]
    metrics = {
        "deterministic": score,
        "components": float(summary["components"]),
        "unstable_components": float(summary["unstable_components"]),
        **{f"family/{k}": float(f["share"]) for k, f in fams.items()},
    }
    worst = sorted(fams.items(), key=lambda kv: kv[1]["share"])[:3]
    text = f"mean family share {score:.4f} over {len(fams)} families; lowest: " + ", ".join(
        f"{k} {f['share']:.3f}" for k, f in worst
    )
    return CheckResult("cases", "passed" if score == 1.0 else "failed", text, metrics)
