"""Requirement: with one-hot features the learner converges to Q^π.

A case passes when, for every seed, the relative error stays below the
configured threshold at each of the last checkpoints of the case's step
budget.
"""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import run_cases
from verifier.scoring import tail_error


def test_tabular(context: VerificationContext) -> CheckResult:
    """Score the share of tabular cases that converge."""
    cases = context.ladder["tabular"]
    runs = run_cases(context, cases)
    threshold = context.scoring.tabular_threshold
    passed, details = 0, []
    for case in cases:
        ok = all(r.ok and tail_error(r.metric) < threshold for r in runs[case.id])
        passed += ok
        details.append({"case": case.id, "params": dict(case.params), "passed": ok,
                        "runs": [r.record() for r in runs[case.id]]})
    score = passed / len(cases) if cases else 0.0
    status = "passed" if passed == len(cases) else "failed"
    return CheckResult("tabular", status, f"{passed}/{len(cases)} tabular cases converged",
                       {"score": score, "passed": float(passed), "cases": float(len(cases))}, details)
