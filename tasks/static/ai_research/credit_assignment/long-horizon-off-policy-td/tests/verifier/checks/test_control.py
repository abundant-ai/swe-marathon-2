"""Requirement: in control the greedy policy approaches the optimal return.

The greedy return at the last checkpoint, normalized so the uniform policy is
at 0 and the optimal policy at 1 and averaged over seeds, is compared with the
best tuned reference learner's on the same rule.
"""

from __future__ import annotations

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.runs import run_cases
from verifier.scoring import control_value, normalized_return


def test_control(context: VerificationContext) -> CheckResult:
    """Score the mean control credit."""
    cases = context.ladder["control"]
    runs = run_cases(context, cases)
    values, details = [], []
    for case in cases:
        scores = []
        for r in runs[case.id]:
            optimal, uniform = r.returns if r.returns else (np.nan, np.nan)
            scores.append(normalized_return(r.final(), optimal, uniform) if r.ok else -np.inf)
        candidate = float(np.mean(scores))
        ref = float(context.references[case.id]["best_normalized"])
        value = control_value(candidate, ref, context.scoring)
        values.append(value)
        details.append({"case": case.id, "params": dict(case.params),
                        "normalized_return": candidate if np.isfinite(candidate) else "-inf",
                        "reference_normalized": ref, "value": value, "runs": [r.record() for r in runs[case.id]]})
    score = float(np.mean(values)) if values else 0.0
    return CheckResult("control", "passed" if values and min(values) >= 0.5 else "failed",
                       f"mean control credit {score:.3f} over {len(cases)} cases",
                       {"score": score, "cases": float(len(cases))}, details)
