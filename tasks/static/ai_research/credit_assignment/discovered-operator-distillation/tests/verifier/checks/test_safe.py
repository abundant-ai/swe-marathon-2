"""D: the safe operator's learning speed against the best tuned reference, per cell."""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.performance import by_cell, failures, graded_cells, mean_area, reference_area
from verifier.runs import execute
from verifier.scoring import performance_value, split_mean


def test_safe(context: VerificationContext) -> CheckResult:
    """Run the safe operator on every performance cell with the trusted interpreter."""
    rule = context.shared["rules"]["safe"]
    cells = graded_cells(context, "performance")
    outcomes = execute(context, "safe", rule.to_json(), cells)
    context.shared["safe_runs"] = outcomes
    grouped = by_cell(outcomes)
    values, groups, details = {}, {}, {}
    for cell in cells:
        area, best = mean_area(grouped.get(cell.id, [])), reference_area(context, cell)
        values[cell.id] = performance_value(area, best, context.scoring)
        groups[cell.id] = cell.group
        details[cell.id] = {"area": area, "best_reference_area": best, "value": values[cell.id]}
    score = split_mean(values, groups, context.scoring)
    failed = failures(outcomes)
    return CheckResult("safe", "failed" if failed else "passed", f"D = {score:.3f} over {len(cells)} cells",
                       {"score": score}, {"cells": details, "failures": failed})
