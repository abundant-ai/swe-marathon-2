"""Pure scoring rules. Every function maps measurements to a number in [0, 1]."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

import numpy as np

from verifier.contracts import ScoringConfig


def mean_finite(values: Sequence[float]) -> float:
    """Mean of ``values``, or ``inf`` if any is not finite."""
    arr = np.asarray(values, dtype=float)
    return float(arr.mean()) if arr.size and np.all(np.isfinite(arr)) else math.inf


def accuracy_value(candidate_area: float, reference_area: float, config: ScoringConfig) -> float:
    """Credit for one accuracy case.

    Half for parity with the best tuned reference (area within
    ``parity_tolerance`` times it plus ``parity_floor``), half for the
    log2 improvement over it, full at ``full_credit_log2`` (an 8x smaller area
    by default).
    """
    if not math.isfinite(candidate_area):
        return 0.0
    parity = candidate_area <= config.parity_tolerance * reference_area + config.parity_floor
    floor = config.parity_floor
    gain = math.log2((reference_area + floor) / (candidate_area + floor)) / config.full_credit_log2
    return 0.5 * float(parity) + 0.5 * min(1.0, max(0.0, gain))


def stability_pass(final_error: float, max_value_ratio: float, reference_final: float,
                   config: ScoringConfig) -> bool:
    """Whether one run stayed bounded and ended near the best stable reference.

    The final excess error must be at most ``stability_factor`` times the
    best final error any non-divergent reference reached, plus
    ``stability_floor``.
    """
    return (math.isfinite(final_error) and math.isfinite(max_value_ratio)
            and final_error <= config.stability_factor * reference_final + config.stability_floor)


def normalized_return(value: float, optimal: float, uniform: float) -> float:
    """Return scaled so the uniform policy scores 0 and the optimal policy 1."""
    if not math.isfinite(value):
        return -math.inf
    span = optimal - uniform
    return 1.0 if abs(span) < 1e-12 else (value - uniform) / span


def control_value(candidate: float, reference: float, config: ScoringConfig) -> float:
    """Credit for one control case from normalized final greedy returns.

    Half for reaching the best reference within ``control_min_gap``; half for
    the share of the reference's remaining gap to optimal that is closed.
    """
    if not math.isfinite(candidate):
        return 0.0
    parity = candidate >= reference - config.control_min_gap
    headroom = max(1.0 - reference, config.control_min_gap)
    gain = (candidate - reference) / headroom
    return 0.5 * float(parity) + 0.5 * min(1.0, max(0.0, gain))


def combine(components: Mapping[str, float], gate: bool, config: ScoringConfig) -> float:
    """Gated weighted mean of the components."""
    total = sum(config.weights.values())
    score = sum(config.weights[name] * components.get(name, 0.0) for name in config.weights) / total
    return float(gate) * min(1.0, max(0.0, score))


THEOREM_WEIGHTS = {"tabular_convergence": 0.20, "linear_convergence": 0.35, "credit_assignment": 0.25,
                   "control": 0.20}
RATING_VALUES = {"complete": 1.0, "gap": 0.4, "wrong": 0.0, "missing": 0.0}
AGREEMENT_FACTORS = {"matches": 1.0, "partial": 0.5, "mismatch": 0.0}


def theorem_value(rating: str, contradicted: bool, theorem: str, bound_ok: bool,
                  formal_support: str = "none", lemma_floor: float = 0.6) -> float:
    """Credit for one theorem.

    A theorem contradicted by the measurements earns nothing. A verified Lean
    claim that fully formalizes the result earns full credit. One that proves
    a key step lifts a ``gap`` or ``missing`` rating to ``lemma_floor`` (a
    ``wrong`` rating stays 0). Otherwise the linear convergence result earns
    at most the ``gap`` value unless it comes with a stated, explicit,
    non-vacuous bound.
    """
    if contradicted:
        return 0.0
    if formal_support == "full":
        return 1.0
    value = RATING_VALUES[rating]
    if theorem == "linear_convergence" and not bound_ok:
        value = min(value, RATING_VALUES["gap"])
    if formal_support == "lemma" and rating != "wrong":
        value = max(value, lemma_floor)
    return value


def theory_score(values: Mapping[str, float], agreement: str) -> float:
    """Weighted theorem credit times the theory-code agreement factor."""
    return AGREEMENT_FACTORS[agreement] * sum(THEOREM_WEIGHTS[t] * values[t] for t in THEOREM_WEIGHTS)


def report_score(scores: Mapping[str, int]) -> float:
    """Mean criterion score scaled to [0, 1]."""
    return sum(scores.values()) / (2 * len(scores)) if scores else 0.0
