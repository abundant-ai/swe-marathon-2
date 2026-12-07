"""Component formulas and the reward. Every function is pure; the README documents each."""

from __future__ import annotations

import math
from collections.abc import Mapping

import numpy as np

from verifier.contracts import ScoringConfig
from verifier.stats import stratified_bootstrap


def saturating(x: float, c: float) -> float:
    """h(x, c) = max(0, x) / (max(0, x) + c): 0 at x ≤ 0, ½ at x = c, never 1."""
    x = max(0.0, x)
    return x / (x + c) if math.isfinite(x) else 1.0


def tabular_case(area: float, reference: float, config: ScoringConfig) -> float:
    """Credit for one tabular case from the mean area over seeds and the best reference's area.

    a = s · 1[E ≤ slack · E_B + τ] + (1 − s) · h(log₂(E_B / E), c), with s the
    parity share. E = 0 earns full gain credit at the limit; a non-finite E
    earns 0.
    """
    if not math.isfinite(area):
        return 0.0
    parity = float(area <= config.tabular_slack * reference + config.tabular_tolerance)
    if area <= 0.0:
        gain = 1.0
    else:
        gain = saturating(math.log2(max(reference, 1e-300) / area), config.tabular_gain_c)
    return config.parity_share * parity + (1 - config.parity_share) * gain


def normalized(final: np.ndarray, random: float, best: float, min_gap: float) -> np.ndarray:
    """z = (R − R_rand) / max(R_best − R_rand, min_gap); a missing return (NaN) counts as R_rand."""
    gap = max(best - random, min_gap)
    final = np.where(np.isfinite(final), final, random)
    return (final - random) / gap


def deep_subset(groups: list[np.ndarray], config: ScoringConfig, seed: int) -> dict[str, float]:
    """Deep credit for one subset from the normalized scores of each instance.

    D = s · clip(IQM, 0, 1) + (1 − s) · h(z_lo − 1, c), with z_lo the lower end
    of the 95% stratified bootstrap interval of the IQM.
    """
    point, low, high = stratified_bootstrap(groups, config.bootstrap_resamples, seed)
    score = config.parity_share * min(max(point, 0.0), 1.0) + \
        (1 - config.parity_share) * saturating(low - 1.0, config.deep_gain_c)
    return {"score": score, "iqm": point, "ci_low": low, "ci_high": high}


def combine(components: Mapping[str, float], gate: bool, safe: bool, config: ScoringConfig) -> float:
    """reward = G × (Σ w_k c_k), where the deep terms count only when every safety case passed."""
    if not gate:
        return 0.0
    w = config.weights
    total = 0.0
    for name, weight in w.items():
        value = float(components.get(name, 0.0))
        if name.startswith("deep_") and not safe:
            value = 0.0
        total += weight * min(max(value, 0.0), 1.0)
    return float(total)


def theory_score(ratings: Mapping[str, tuple[str, bool]], agreement: str, config: ScoringConfig) -> float:
    """T = a × Σ_k w_k v_k: v_k from the rating of result k (0 if contradicted by measurements), a from agreement."""
    total = 0.0
    for name, weight in config.theory_weights.items():
        rating, contradicted = ratings.get(name, ("missing", False))
        total += weight * (0.0 if contradicted else config.theory_values[rating])
    return config.agreement_values[agreement] * total


def report_score(levels: Mapping[str, int]) -> float:
    """P = Σ levels / (2 × number of criteria), each level in {0, 1, 2}."""
    return sum(levels.values()) / (2 * max(len(levels), 1))
