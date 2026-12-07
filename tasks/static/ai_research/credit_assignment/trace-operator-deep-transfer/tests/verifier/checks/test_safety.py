"""Requirement: the expected operator is a safe contraction, including on deep-shaped batches.

For each private case (see ``safety.py``): exact enumeration of every window
from each checked start pair, at three auxiliary states, checking the fixed
point Q^π and a contraction ratio of at most 1 − margin on seven Q pairs;
layered plain cases also run greedy iteration to Q*. Plain cases use the
tabular shape and float64; disguised cases render the MDP as 10 × 10 × C
grids with 128-dim features, float32, γ = 0.99, and the deep batch shape.

Score: the fraction of cases passed. The deep components count only when
every case passes (the ``passed`` status of this check).
"""

from __future__ import annotations

from verifier import safety
from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.jobs import Job
from verifier.source import DEEP_SHAPE, TABULAR_SHAPE, run_trusted, spec_of_safety


def test_safety(context: VerificationContext) -> CheckResult:
    """Run every safety case."""
    cases = context.cases["safety"]
    scoring = context.scoring
    tolerances = {"fp64": scoring.fixed_point_tol64, "fp32": scoring.fixed_point_tol32,
                  "margin": scoring.contraction_margin, "c32": scoring.contraction_tol32}
    jobs, failures = [], {}
    for case in cases:
        shape = TABULAR_SHAPE if case["tier"] == "plain" else DEEP_SHAPE
        spec = spec_of_safety(case)
        try:
            bundle = context.operator.bundle(spec, safety.SLOTS, shape["windows"], shape["length"], shape["float"])
        except CandidateFailure as exc:
            failures[case["name"]] = str(exc)
            continue
        jobs.append(Job(case["name"], "verifier.work:safety_job",
                        {"bundle": bundle, "case": case, "spec": spec, "windows": shape["windows"],
                         "length": shape["length"], "tolerances": tolerances, "salt": context.salt},
                        context.limits.job_seconds_safety))
    records = {}
    for result in run_trusted(context, jobs):
        if result.ok:
            records[result.name] = result.value
        else:
            failures[result.name] = result.error
    passed = [c["name"] for c in cases if records.get(c["name"], {}).get("passed")]
    score = len(passed) / len(cases)
    failed = [c["name"] for c in cases if c["name"] not in passed]
    worst = max((r["max_ratio"] for r in records.values()), default=float("inf"))
    metrics = {"score": score, "cases": float(len(cases)), "cases_passed": float(len(passed)),
               "max_contraction_ratio": float(worst),
               "plain_passed": float(sum(1 for c in cases if c["tier"] == "plain" and c["name"] in passed)),
               "disguised_passed": float(sum(1 for c in cases if c["tier"] != "plain" and c["name"] in passed))}
    details = {"records": records, "errors": {k: v[:2000] for k, v in failures.items()}}
    if failed:
        reasons = []
        for name in failed[:6]:
            if name in failures:
                reasons.append(f"{name}: {failures[name].splitlines()[0][:160]}")
            else:
                stages = records[name]["stages"]
                bad = [f"{s} (fp {v.get('fixed_point_error', float('nan')):.2e}, ratio "
                       f"{v.get('max_ratio', float('nan')):.4f})" for s, v in stages.items() if not v["passed"]]
                control = records[name].get("control_error")
                if control is not None and control > 1e-6:
                    bad.append(f"control error {control:.2e}")
                reasons.append(f"{name}: " + ", ".join(bad))
        return CheckResult("safety", "failed", f"{len(passed)}/{len(cases)} cases passed; " + "; ".join(reasons),
                           metrics, details)
    return CheckResult("safety", "passed", f"all {len(cases)} cases passed (largest ratio {worst:.4f})", metrics,
                       details)
