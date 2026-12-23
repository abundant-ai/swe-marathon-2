"""Every case, run live with the gold (twice) and the submission, compared output by output
(grade.py). Metrics: the deterministic score (mean family share) and each family's share."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import kill_user, netns_works, nonet_works, reset_shared_paths


def test_cases(context: VerificationContext) -> CheckResult:
    reset_shared_paths(context.run, context.uid)
    out = context.run / "grade"
    v = context.here / "verifier"
    net_flag = ["--netns"] if netns_works(context.uid) else (["--nonet"] if nonet_works(context.uid) else [])
    cmd = [sys.executable, str(v / "grade.py"), str(context.data / "cases"), str(context.data / "tree"), str(out),
           "--cand", str(context.app), "--gold", str(context.gold), "--uid", str(context.uid),
           "--jobs", str(min(16, context.workers)), "--excluded", str(v / "data/excluded.json"),
           *net_flag]
    log = context.output / "grade.log"
    try:
        with open(log, "w") as f:
            p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, timeout=context.grade_timeout)
    except subprocess.TimeoutExpired:
        raise EvaluationError("grade.py timed out")
    finally:
        kill_user(context.uid)
    print(log.read_text()[-6000:], flush=True)
    if p.returncode != 0:
        raise EvaluationError(f"grade.py failed (exit {p.returncode}); see grade.log")
    summary = json.load(open(out / "summary.json"))
    shutil.copy(out / "results.jsonl", context.output / "results.jsonl")
    if (out / "diffs.txt").is_file():
        shutil.copy(out / "diffs.txt", context.output / "diffs.txt")
    shutil.rmtree(context.run, ignore_errors=True)   # nothing of the gold's stays behind
    reset_shared_paths(context.run, context.uid)
    context.report["grade"] = summary
    score = summary["score"]
    fams = summary["families"]
    metrics = {"deterministic": score, "components": float(summary["components"]),
               "unstable_components": float(summary["unstable_components"]),
               **{f"family/{k}": f["share"] for k, f in fams.items()}}
    worst = sorted(fams.items(), key=lambda kv: kv[1]["share"])[:3]
    text = (f"mean family share {score:.4f} over {len(fams)} families; lowest: "
            + ", ".join(f"{k} {f['share']:.3f}" for k, f in worst))
    return CheckResult("cases", "passed" if score == 1.0 else "failed", text, metrics)
