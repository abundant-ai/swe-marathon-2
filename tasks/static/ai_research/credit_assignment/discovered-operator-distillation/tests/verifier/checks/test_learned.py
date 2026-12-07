"""L: the learned rule's learning speed against the best tuned reference, per cell."""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.performance import by_cell, failures, graded_cells, mean_area, reference_area
from verifier.runs import execute
from verifier.scoring import performance_value, split_mean


def test_learned(context: VerificationContext) -> CheckResult:
    """Run the learned rule on every training-family and held-out cell; score each against its reference."""
    cells = graded_cells(context, "performance")
    held = frozenset(c.id for c in cells if c.group == "heldout")
    outcomes = execute(context, "learned", None, cells, probe_cells=held)
    context.shared["learned_runs"] = outcomes
    grouped = by_cell(outcomes)
    values, groups, details = {}, {}, {}
    for cell in cells:
        area, best = mean_area(grouped.get(cell.id, [])), reference_area(context, cell)
        values[cell.id] = performance_value(area, best, context.scoring)
        groups[cell.id] = cell.group
        details[cell.id] = {"area": area, "best_reference_area": best, "value": values[cell.id],
                            "best_reference": context.references[cell.id].get("best_name")}
    score = split_mean(values, groups, context.scoring)
    failed = failures(outcomes)
    used = any(o.used_operator for o in outcomes)
    if used:
        score = 0.0
        failed.insert(0, "the learned rule evaluated a submitted closed-form operator during runs")
    status = "failed" if failed else "passed"
    explanation = f"L = {score:.3f} over {len(cells)} cells" + (f"; {len(failed)} problems" if failed else "")
    return CheckResult("learned", status, explanation, {"score": score}, {"cells": details, "failures": failed})
