"""Requirement: with one-hot features the learner converges to Q^π and beats the references.

Each case is worth half for convergence: for every seed, the relative error
stays below the configured threshold at each of the last checkpoints of the
case's step budget. The other half is the improvement in mean error over the
checkpoints on the best tuned reference, on the same rule as the accuracy
check, and like there it counts only when every stability case passed.
"""

from __future__ import annotations

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import run_cases
from verifier.scoring import accuracy_value, mean_finite, tabular_value, tail_error


def test_tabular(context: VerificationContext) -> CheckResult:
    """Score the mean tabular credit."""
    cases = context.ladder["tabular"]
    runs = run_cases(context, cases)
    threshold = context.scoring.tabular_threshold
    stability = context.completed.get("stability")
    stable = stability is not None and stability.status == "passed"
    values, converged, details = [], 0, []
    for case in cases:
        ok = all(r.ok and tail_error(r.metric) < threshold for r in runs[case.id])
        area = mean_finite([r.area() if r.ok else float("inf") for r in runs[case.id]])
        ref = float(context.references[case.id]["best_area"])
        value = tabular_value(ok, area, ref, context.scoring, stable)
        converged += ok
        values.append(value)
        details.append({"case": case.id, "params": dict(case.params), "converged": ok,
                        "area": area if np.isfinite(area) else "inf", "reference_area": ref,
                        "reference": context.references[case.id].get("best_name"),
                        "improvement": accuracy_value(area, ref, context.scoring), "value": value,
                        "runs": [r.record() for r in runs[case.id]]})
    score = float(np.mean(values)) if values else 0.0
    return CheckResult("tabular", "passed" if score >= 0.5 else "failed",
                       f"{converged}/{len(cases)} tabular cases converged; mean credit {score:.3f} with improvement "
                       f"over the best reference counted only if stability passed ({'yes' if stable else 'no'})",
                       {"score": score, "converged": float(converged), "stability_passed": float(stable),
                        "cases": float(len(cases))}, details)
