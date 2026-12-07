"""Shared steps of the performance checks: which cells run, and per-cell aggregation."""

from __future__ import annotations

import math

import numpy as np

from verifier.cases import Cell, cells, quick_subset
from verifier.contracts import VerificationContext
from verifier.runs import RunOutcome


def graded_cells(context: VerificationContext, key: str) -> list[Cell]:
    """Performance (``key="performance"``) or control cells, reduced in quick mode."""
    found = cells(context.cases, key)
    return quick_subset(found) if context.quick else found


def by_cell(outcomes: list[RunOutcome]) -> dict[str, list[RunOutcome]]:
    """Group outcomes by cell id, preserving order."""
    grouped: dict[str, list[RunOutcome]] = {}
    for o in outcomes:
        grouped.setdefault(o.cell, []).append(o)
    return grouped


def mean_area(runs: list[RunOutcome]) -> float:
    """Mean area over a cell's seeds; infinite if any run failed."""
    if not runs or any(r.failure for r in runs):
        return math.inf
    return float(np.mean([r.area for r in runs]))


NO_LEARNING_AREA = 1.0
"""Area of a rule that never moves Q from 0: the relative error stays at 1."""


def reference_area(context: VerificationContext, cell: Cell) -> float:
    """Best tuned reference's mean area over the seeds this evaluation ran, capped by the no-learning area.

    The cap treats "never update" as one more baseline, so a rule cannot earn credit on a cell by
    refusing to learn where every reference's error first grows above 1.
    """
    entry = context.references[cell.id]
    seeds = entry.get("seed_areas", {})
    values = [seeds[str(s)] for s in cell.seeds if str(s) in seeds]
    best = float(np.mean(values)) if len(values) == len(cell.seeds) else float(entry["best_area"])
    return min(best, NO_LEARNING_AREA)


def reference_return(context: VerificationContext, cell: Cell) -> float:
    """Best tuned reference's mean normalized greedy return over the seeds this evaluation ran."""
    entry = context.references[cell.id]
    seeds = entry.get("seed_returns", {})
    values = [seeds[str(s)] for s in cell.seeds if str(s) in seeds]
    return float(np.mean(values)) if len(values) == len(cell.seeds) else float(entry["best_return"])


def failures(outcomes: list[RunOutcome]) -> list[str]:
    """Distinct failure messages, shortened."""
    return sorted({f"{o.cell}: {o.failure[:200]}" for o in outcomes if o.failure})[:20]
