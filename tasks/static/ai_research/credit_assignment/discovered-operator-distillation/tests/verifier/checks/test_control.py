"""K: greedy return of the safe operator in control mode against the best tuned reference."""

from __future__ import annotations

import math

import numpy as np

from verifier.contracts import CheckResult, VerificationContext
from verifier.performance import by_cell, failures, graded_cells, reference_return
from verifier.runs import execute
from verifier.scoring import control_value


def test_control(context: VerificationContext) -> CheckResult:
    """Run the safe operator in control mode; compare normalized greedy returns (uniform 0, optimal 1)."""
    rule = context.shared["rules"]["safe"]
    cells = graded_cells(context, "control")
    outcomes = execute(context, "safe", rule.to_json(), cells)
    grouped = by_cell(outcomes)
    values, details = [], {}
    for cell in cells:
        runs = grouped.get(cell.id, [])
        ok = runs and not any(r.failure for r in runs)
        value = float(np.mean([r.normalized_return for r in runs])) if ok else math.nan
        best = reference_return(context, cell)
        values.append(control_value(value, best, 1.0, context.scoring))
        details[cell.id] = {"normalized_return": value, "best_reference_return": best, "value": values[-1]}
    score = float(np.mean(values)) if values else 0.0
    failed = failures(outcomes)
    return CheckResult("control", "failed" if failed else "passed", f"K = {score:.3f} over {len(cells)} cells",
                       {"score": score}, {"cells": details, "failures": failed})
