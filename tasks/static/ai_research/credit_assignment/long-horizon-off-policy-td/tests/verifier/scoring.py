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
    """Credit for one case: improvement over the best tuned reference only.

    The credit is log2(E_B / max(E, E_B / 2^full_credit_log2)) / full_credit_log2, clipped to
    [0, 1], with E the candidate's mean excess error over the checkpoints and E_B the
    reference's. Matching the reference earns 0; an eightfold smaller error (by default), or
    zero error, earns 1 on every case. ``accuracy_epsilon`` only guards a reference at zero.
    """
    if not math.isfinite(candidate_area):
        return 0.0
    reference = max(reference_area, config.accuracy_epsilon)
    best = reference / 2.0 ** config.full_credit_log2
    gain = math.log2(reference / max(candidate_area, best)) / config.full_credit_log2
    return min(1.0, max(0.0, gain))


def stability_pass(tail: Sequence[float], reference_tail: Sequence[float], config: ScoringConfig) -> bool:
    """Whether one run stayed bounded and settled near the best stable reference.

    ``tail`` is the run's excess error at each of the last ``TAIL_CHECKPOINTS`` checkpoints, and
    ``reference_tail`` the best tuned non-divergent reference's at the same checkpoints, taking its
    worst seed at each. Every checkpoint must be at most ``stability_factor`` times the
    reference's plus ``stability_floor``, so a run that oscillates or drifts at the end fails.
    """
    tail = np.asarray(tail, dtype=float)[-TAIL_CHECKPOINTS:]
    ref = np.asarray(reference_tail, dtype=float)[-TAIL_CHECKPOINTS:]
    if tail.size != TAIL_CHECKPOINTS or ref.size != TAIL_CHECKPOINTS or not np.all(np.isfinite(tail)):
        return False
    return bool(np.all(tail <= config.stability_factor * ref + config.stability_floor))


def pointwise_worst(curves: Sequence[Sequence[float]]) -> list[float]:
    """The largest value over runs at each of the last ``TAIL_CHECKPOINTS`` checkpoints."""
    return [float(v) for v in np.max([np.asarray(c, dtype=float)[-TAIL_CHECKPOINTS:] for c in curves], axis=0)]


def normalized_return(value: float, optimal: float, uniform: float) -> float:
    """Return scaled so the uniform policy scores 0 and the optimal policy 1."""
    if not math.isfinite(value):
        return -math.inf
    span = optimal - uniform
    return 1.0 if abs(span) < 1e-12 else (value - uniform) / span


def control_value(candidate: float, reference: float, config: ScoringConfig) -> float:
    """Credit for one control case from the normalized final greedy return.

    Nothing unless the candidate beats the uniform policy (0). Full credit within
    ``control_min_gap`` of optimal (1), whatever the reference. Otherwise half for reaching
    the anchor, the best tuned reference floored at uniform, within ``control_min_gap``, and half
    for the share of the anchor's remaining gap to optimal that is closed.
    """
    if not math.isfinite(candidate) or candidate <= 0.0:
        return 0.0
    tolerance = config.control_min_gap
    if candidate >= 1.0 - tolerance:
        return 1.0
    anchor = max(reference, 0.0)
    parity = candidate >= anchor - tolerance
    gain = (candidate - anchor) / max(1.0 - anchor, tolerance)
    return 0.5 * float(parity) + 0.5 * min(1.0, max(0.0, gain))


def tabular_value(converged: bool, candidate_area: float, reference_area: float, config: ScoringConfig,
                  stable: bool = True) -> float:
    """Credit for one tabular case: half for the convergence threshold, half for improvement.

    The improvement half counts only when ``stable``: every stability case passed.
    """
    return 0.5 * float(converged) + 0.5 * float(stable) * accuracy_value(candidate_area, reference_area, config)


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
