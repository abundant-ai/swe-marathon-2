"""Requirement: long-horizon credit assignment beats tuned references.

For each ladder case the area under the excess-error curve, averaged over
seeds, is compared with the best tuned reference learner's. Credit combines
parity with the reference and a capped log-scale improvement over it.
"""

from __future__ import annotations

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import run_cases
from verifier.scoring import accuracy_value, mean_finite


def test_accuracy(context: VerificationContext) -> CheckResult:
    """Score the mean credit over the accuracy ladder."""
    cases = context.ladder["accuracy"]
    runs = run_cases(context, cases)
    values, details = [], []
    for case in cases:
        area = mean_finite([r.area() if r.ok else float("inf") for r in runs[case.id]])
        ref = float(context.references[case.id]["best_area"])
        value = accuracy_value(area, ref, context.scoring)
        values.append(value)
        details.append({"case": case.id, "tier": case.tier, "family": case.family, "params": dict(case.params),
                        "area": area if np.isfinite(area) else "inf", "reference_area": ref,
                        "reference": context.references[case.id].get("best_name"), "value": value,
                        "runs": [r.record() for r in runs[case.id]]})
    score = float(np.mean(values)) if values else 0.0
    tiers = sorted({c.tier for c in cases})
    metrics = {"score": score, "cases": float(len(cases))}
    for tier in tiers:
        metrics[f"tier_{tier}"] = float(np.mean([v for v, c in zip(values, cases, strict=True) if c.tier == tier]))
    beat = sum(v > 0.5 for v in values)
    return CheckResult("accuracy", "passed" if values and min(values) >= 0.5 else "failed",
                       f"mean credit {score:.3f}; improved on the best reference in {beat}/{len(cases)} cases",
                       metrics, details)
