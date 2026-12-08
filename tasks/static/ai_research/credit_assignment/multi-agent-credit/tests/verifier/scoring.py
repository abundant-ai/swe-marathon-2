"""Per-case terms and the reward formula.

For an error E (lower is better) against the best tuned reference's E_B:

    E_B ← min(E_B, 1)   (1 is the error of predicting zero credit),
    u = max(0, log₂(E_B / max(E, τ))),
    e = 0.5 · 1[E ≤ parity_factor · E_B + τ and E ≤ trivial_margin] + 0.5 · u / (u + c).

Parity therefore also requires beating the all-zero prediction by a margin. For control, with
returns G (candidate), G_B (best reference, at least the uniform policy's G_U), and G* (optimal):

    e = 0.5 · 1[G ≥ G_B − τ_G and G − G_U ≥ trivial_gain · (G* − G_U)]
        + 0.5 · clip((G − G_B) / (G* − G_B), 0, 1),

with τ_G = max(τ, RETURN_TOLERANCE · (G* − G_U)), a tolerance on the scale of the game's returns,

and the parity indicator alone (worth 1) when G* − G_B is below ``control_min_gap`` · |G*|.

reward = C × Σ_k w_k · component_k, with C the contract gate.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from verifier.contracts import Scoring


def curve_area(errors: Sequence[float], cap: float) -> float:
    """Mean of the errors over the checkpoints, each capped at ``cap``; ``cap`` if any is not finite."""
    if not errors:
        return cap
    return sum(min(e, cap) if math.isfinite(e) else cap for e in errors) / len(errors)


TRIVIAL_ERROR = 1.0  # relative error of predicting zero credit (or a zero gradient)
TRIVIAL_MARGIN = 0.9  # parity also needs an error at most this
TRIVIAL_GAIN = 0.05  # control parity also needs this fraction of the uniform-to-optimal gap
RETURN_TOLERANCE = 1e-4  # control parity tolerance, as a fraction of the uniform-to-optimal gap


def improvement_term(error: float, best: float, scoring: Scoring) -> float:
    """The per-case term for an error against the best reference's error (capped at the trivial error)."""
    if not math.isfinite(error):
        return 0.0
    best = min(best, TRIVIAL_ERROR)
    parity = 1.0 if error <= scoring.parity_factor * best + scoring.tau and error <= TRIVIAL_MARGIN else 0.0
    u = max(0.0, math.log2(max(best, scoring.tau) / max(error, scoring.tau)))
    return 0.5 * parity + 0.5 * u / (u + scoring.doubling_scale)


def control_term(value: float, best: float, optimal: float, uniform: float, scoring: Scoring) -> float:
    """The per-case control term."""
    if not math.isfinite(value):
        return 0.0
    best = max(best, uniform)
    gain = value - uniform >= TRIVIAL_GAIN * (optimal - uniform)
    tolerance = max(scoring.tau, RETURN_TOLERANCE * abs(optimal - uniform))
    parity = 1.0 if value >= best - tolerance and gain else 0.0
    gap = optimal - best
    if gap < scoring.control_min_gap * max(abs(optimal), 1e-12):
        return parity  # nothing is left to improve on: parity earns the whole term
    return 0.5 * parity + 0.5 * min(max((value - best) / gap, 0.0), 1.0)


def combine(components: Mapping[str, float], gate: bool, scoring: Scoring) -> float:
    """The reward: the gate times the weighted sum of components, clipped to [0, 1]."""
    if not gate:
        return 0.0
    total = sum(scoring.weights[k] * min(max(components.get(k, 0.0), 0.0), 1.0) for k in scoring.weights)
    return min(max(total, 0.0), 1.0)
