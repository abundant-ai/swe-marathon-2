"""Turn run outcomes and judge ratings into reward components. Every number here is pure arithmetic."""

from __future__ import annotations

import math
import statistics
from typing import Any

from verifier.config import Scoring
from verifier.contracts import RunOutcome


def frontier(rung_solved: list[tuple[int, bool]]) -> int:
    """Largest rung such that it and every lower rung are solved; 0 if the lowest is not."""
    best = 0
    for rung, ok in sorted(rung_solved):
        if not ok:
            break
        best = rung
    return best


def row_score(rung_solved: list[tuple[int, bool]], reference_frontier: float, scoring: Scoring) -> dict[str, float]:
    """``0.5 * solved fraction + 0.5 * clip(log2(F / F_ref) / log2(c_top / F_ref), 0, 1)``.

    ``F_ref`` is floored at ``min_reference_frontier``. When it already reaches
    the top rung the row counts only its solved fraction.
    """
    fraction = sum(ok for _, ok in rung_solved) / len(scoring.rungs)
    f = frontier(rung_solved)
    f_ref = max(float(reference_frontier), float(scoring.min_reference_frontier))
    if f_ref >= scoring.top_rung:
        return {"score": fraction, "fraction": fraction, "frontier": f, "reference_frontier": f_ref, "log_term": 0.0}
    log_term = 0.0
    if f > 0:
        log_term = min(max(math.log2(f / f_ref) / math.log2(scoring.top_rung / f_ref), 0.0), 1.0)
    return {"score": 0.5 * fraction + 0.5 * log_term, "fraction": fraction, "frontier": f,
            "reference_frontier": f_ref, "log_term": log_term}


def value_accuracy(outcomes: list[RunOutcome]) -> float:
    """``clip(1 - |gap - exact| / |exact|, 0, 1)`` for the median reported gap; 0 if no finite gap."""
    gaps = [o.metrics.get("value_gap", math.nan) for o in outcomes if o.ok]
    gaps = [g for g in gaps if isinstance(g, (int, float)) and math.isfinite(g)]
    exact = next((o.metrics.get("exact_gap") for o in outcomes if o.ok), None)
    if not gaps or not exact:
        return 0.0
    return min(max(1.0 - abs(statistics.median(gaps) - exact) / abs(exact), 0.0), 1.0)


def theory_value(ratings: dict[str, str]) -> float:
    """Mean of complete = 1, gap = 0.5, wrong or missing = 0 over the three theory items."""
    table = {"complete": 1.0, "gap": 0.5, "wrong": 0.0, "missing": 0.0}
    return sum(table[r] for r in ratings.values()) / max(len(ratings), 1)


def agreement_factor(scaling_contradicted: bool, label_disagreement: float | None, scoring: Scoring) -> float:
    """1, minus 0.5 if the claimed scaling contradicts the measured frontiers, minus 0.5 if failure labels disagree."""
    factor = 1.0
    if scaling_contradicted:
        factor -= 0.5
    if label_disagreement is not None and label_disagreement > scoring.label_disagreement_fraction:
        factor -= 0.5
    return max(factor, 0.0)


def report_value(ratings: dict[str, str]) -> float:
    """Mean of strong = 1, partial = 0.5, weak or missing = 0 over the report criteria."""
    table = {"strong": 1.0, "partial": 0.5, "weak": 0.0, "missing": 0.0}
    return sum(table[r] for r in ratings.values()) / max(len(ratings), 1)


def reward(gate: bool, components: dict[str, float], scoring: Scoring) -> float:
    """``G * sum(weight * component)``, every component clipped to [0, 1]."""
    if not gate:
        return 0.0
    total = sum(w * min(max(float(components.get(k, 0.0)), 0.0), 1.0) for k, w in scoring.weights.items())
    return round(total, 6)


def describe(components: dict[str, float], scoring: Scoring) -> dict[str, Any]:
    return {k: {"value": components.get(k, 0.0), "weight": w} for k, w in scoring.weights.items()}
