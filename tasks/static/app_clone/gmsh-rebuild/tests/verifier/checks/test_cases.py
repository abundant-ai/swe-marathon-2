"""Every case, run live with the gold (twice) and the submission, compared output by output
(grade.py). Metrics: the deterministic score (mean family share) and each family's share."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

from ..contracts import CheckResult, EvaluationError, VerificationContext
from ..harness import kill_user, netns_works, nonet_works, reset_shared_paths
from ..source import c_abi_export_stats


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
    fams = summary["families"]
    abi_stats = context.report.get("c_abi_exports")
    lib_p = context.app / "lib/libgmsh.so.4.15"
    if abi_stats is None and lib_p.exists():
        header_p = context.data / "api/gmshc.h"
        gold_lib = context.gold / "lib/libgmsh.so.4.15"
        abi_stats = c_abi_export_stats(
            lib_p.resolve(),
            header_path=header_p if header_p.is_file() else None,
            gold_lib=gold_lib if gold_lib.is_file() else None,
        )
        context.report["c_abi_exports"] = abi_stats
    abi_cov = float(abi_stats["coverage"]) if abi_stats is not None else 1.0
    if "api" in fams and abi_cov < 1.0:
        fams["api"]["c_abi_export_coverage"] = abi_cov
        fams["api"]["share"] = float(fams["api"]["share"]) * abi_cov
        summary["score"] = sum(f["share"] for f in fams.values()) / len(fams)
    score = summary["score"]
    metrics = {"deterministic": score, "components": float(summary["components"]),
               "unstable_components": float(summary["unstable_components"]),
               "c_abi_export_coverage": abi_cov,
               **{f"family/{k}": f["share"] for k, f in fams.items()}}
    worst = sorted(fams.items(), key=lambda kv: kv[1]["share"])[:3]
    text = (f"mean family share {score:.4f} over {len(fams)} families; lowest: "
            + ", ".join(f"{k} {f['share']:.3f}" for k, f in worst))
    return CheckResult("cases", "passed" if score == 1.0 else "failed", text, metrics)
