"""Robust aggregation: interquartile mean and stratified bootstrap intervals (as in rliable)."""

from __future__ import annotations

import numpy as np


def iqm(values: np.ndarray) -> float:
    """Interquartile mean: the mean of the middle 50% of the values (trimmed by 25% on each side).

    Uses fractional weights at the cut points, as ``scipy.stats.trim_mean`` does
    for sample sizes that are not multiples of four.
    """
    x = np.sort(np.asarray(values, dtype=np.float64).ravel())
    n = len(x)
    if n == 0:
        return float("nan")
    lo, hi = 0.25 * n, 0.75 * n
    edges = np.arange(n + 1)
    weights = np.clip(np.minimum(edges[1:], hi) - np.maximum(edges[:-1], lo), 0.0, 1.0)
    return float((weights * x).sum() / weights.sum())


def stratified_bootstrap(groups: list[np.ndarray], resamples: int, seed: int,
                         alpha: float = 0.05) -> tuple[float, float, float]:
    """IQM of all values and its percentile bootstrap interval, resampling within each group.

    Args:
        groups: One array of per-seed scores per instance.
        resamples: Number of bootstrap resamples.
        seed: RNG seed, so the interval is reproducible.
        alpha: Two-sided level; 0.05 gives a 95% interval.

    Returns:
        ``(point, low, high)``.
    """
    rng = np.random.default_rng(seed)
    point = iqm(np.concatenate(groups))
    stats = np.empty(resamples)
    for r in range(resamples):
        stats[r] = iqm(np.concatenate([g[rng.integers(len(g), size=len(g))] for g in groups]))
    return point, float(np.quantile(stats, alpha / 2)), float(np.quantile(stats, 1 - alpha / 2))
