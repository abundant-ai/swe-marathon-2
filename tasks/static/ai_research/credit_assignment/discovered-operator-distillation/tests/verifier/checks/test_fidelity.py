"""F: how closely the faithful operator reproduces the learned rule on held-out cells."""

from __future__ import annotations

import numpy as np
from rulelab.types import StepInputs

from verifier.contracts import CheckResult, VerificationContext
from verifier.performance import by_cell, graded_cells, mean_area
from verifier.runs import execute
from verifier.scoring import area_ratio, fidelity, r_squared


def probe_r2(rule, probes: list[dict[str, np.ndarray]]) -> float:
    """R^2 of the faithful operator's w*G against the learned rule's on the kept batches of one cell."""
    if not probes:
        return 0.0
    ref, est = [], []
    for probe in probes:
        steps = StepInputs.from_arrays(probe)
        G, w = rule.targets(steps)
        mask = steps.mask
        ref.append((probe["w"] * probe["G"])[mask])
        est.append((w * G)[mask])
    return r_squared(np.concatenate(ref), np.concatenate(est))


def test_fidelity(context: VerificationContext) -> CheckResult:
    """Compare learning-curve areas and probe outputs of the faithful operator with the learned rule."""
    rule = context.shared["rules"]["faithful"]
    cells = [c for c in graded_cells(context, "performance") if c.group == "heldout"]
    outcomes = execute(context, "faithful", rule.to_json(), cells)
    context.shared["faithful_runs"] = outcomes
    faithful = by_cell(outcomes)
    learned = by_cell(context.shared.get("learned_runs", []))
    ratios, r2s, details = [], [], {}
    for cell in cells:
        runs = learned.get(cell.id, [])
        ratio = area_ratio(mean_area(runs), mean_area(faithful.get(cell.id, [])), context.scoring)
        probes = [p for r in runs for p in r.probes]
        r2 = probe_r2(rule, probes)
        ratios.append(ratio)
        r2s.append(r2)
        details[cell.id] = {"area_ratio": ratio, "r2": r2, "probe_batches": len(probes),
                            "faithful_area": mean_area(faithful.get(cell.id, [])), "learned_area": mean_area(runs)}
    score = fidelity(ratios, r2s)
    return CheckResult("fidelity", "passed", f"F = {score:.3f} (mean area ratio {np.mean(ratios):.3f}, "
                       f"mean R^2 {np.mean(r2s):.3f})", {"score": score}, details)
