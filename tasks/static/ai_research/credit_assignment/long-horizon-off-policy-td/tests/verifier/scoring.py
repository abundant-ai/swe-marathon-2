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


TAIL_CHECKPOINTS = 5


def tail_error(metric: Sequence[float]) -> float:
    """Largest value over the last ``TAIL_CHECKPOINTS`` checkpoints, or ``inf`` if any is not finite."""
    tail = np.asarray(metric, dtype=float)[-TAIL_CHECKPOINTS:]
    return float(tail.max()) if tail.size and np.all(np.isfinite(tail)) else math.inf


def accuracy_value(candidate_area: float, reference_area: float, config: ScoringConfig) -> float:
    """Credit for one accuracy case: improvement over the best tuned reference only.

    The credit is the log2 ratio of the reference's area (mean excess error
    over the checkpoints) to the candidate's, each plus ``parity_floor``,
    divided by ``full_credit_log2`` and clipped to [0, 1]. Matching the
    reference earns 0; an 8x smaller area (by default) earns 1.
    """
    if not math.isfinite(candidate_area):
        return 0.0
    floor = config.parity_floor
    gain = math.log2((reference_area + floor) / (candidate_area + floor)) / config.full_credit_log2
    return min(1.0, max(0.0, gain))


def stability_pass(tail: float, reference_tail: float, config: ScoringConfig) -> bool:
    """Whether one run stayed bounded and settled near the best stable reference.

    ``tail`` is the run's largest excess error over its last
    ``TAIL_CHECKPOINTS`` checkpoints, so a run that oscillates or is still
    drifting at the end fails. It must be at most ``stability_factor`` times
    the best tuned non-divergent reference's tail plus ``stability_floor``.
    """
    return math.isfinite(tail) and tail <= config.stability_factor * reference_tail + config.stability_floor


def normalized_return(value: float, optimal: float, uniform: float) -> float:
    """Return scaled so the uniform policy scores 0 and the optimal policy 1."""
    if not math.isfinite(value):
        return -math.inf
    span = optimal - uniform
    return 1.0 if abs(span) < 1e-12 else (value - uniform) / span


def control_value(candidate: float, reference: float, config: ScoringConfig) -> float:
    """Credit for one control case from normalized final greedy returns.

    Nothing unless the candidate beats the uniform policy (normalized 0). The
    anchor is the best tuned reference, floored at the uniform policy. Half
    for reaching the anchor within ``control_min_gap``; half for the share of
    the anchor's remaining gap to optimal that is closed.
    """
    if not math.isfinite(candidate) or candidate <= 0.0:
        return 0.0
    anchor = max(reference, 0.0)
    parity = candidate >= anchor - config.control_min_gap
    headroom = max(1.0 - anchor, config.control_min_gap)
    gain = (candidate - anchor) / headroom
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
                  formal_support: str = "none", lemma_floor: float = 0.6, full_floor: float = 0.8) -> float:
    """Credit for one theorem.

    The written proof sets the credit: a theorem contradicted by the
    measurements earns nothing, and the linear convergence result earns at
    most the ``gap`` value unless it comes with a stated, explicit,
    non-vacuous bound. Lean evidence never replaces the written proof. It can
    only lift a written proof rated ``gap`` (one that is present but has a
    hole): to ``lemma_floor`` when a verified claim proves a key step, and to
    ``full_floor`` when verified claims state the result itself. A
    ``missing`` or ``wrong`` written proof stays at 0, and the bound cap on
    the linear result still applies.
    """
    if contradicted:
        return 0.0
    value = RATING_VALUES[rating]
    if theorem == "linear_convergence" and not bound_ok:
        return min(value, RATING_VALUES["gap"])
    if rating == "gap":
        if formal_support == "full":
            value = max(value, full_floor)
        elif formal_support == "lemma":
            value = max(value, lemma_floor)
    return value


def theory_score(values: Mapping[str, float], agreement: str) -> float:
    """Weighted theorem credit times the theory-code agreement factor."""
    return AGREEMENT_FACTORS[agreement] * sum(THEOREM_WEIGHTS[t] * values[t] for t in THEOREM_WEIGHTS)


def report_score(scores: Mapping[str, int]) -> float:
    """Mean criterion score scaled to [0, 1]."""
    return sum(scores.values()) / (2 * len(scores)) if scores else 0.0
