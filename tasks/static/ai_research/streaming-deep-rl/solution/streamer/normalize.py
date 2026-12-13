"""Online normalisation of observations and rewards.

Everything the learner sees is scaled by constants it does not know and is
permuted into an order it does not know, so the learner carries its own running
statistics and works on standardised quantities.  The statistics are running
means and variances with a saturating effective count: exact averaging for the
first ``LEARNING_HORIZON`` samples, exponential forgetting afterwards, so that
a change of interface part way through a run is absorbed in a few thousand
steps.

Vector observations are folded in one sample at a time (Welford); image
observations are folded in as a batch of pixels, one channel statistic per
image.  Either way the feature axis is the last axis of the observation.

Blank observations - the ones the dropouts regime replaces by zeros - are not
allowed to touch the statistics, because a stream of zeros would drag the mean
towards zero and shrink the variance.
"""

from __future__ import annotations

import jax.numpy as jnp

from .config import NORM_CLIP, NORM_HORIZON

LEARNING_HORIZON = NORM_HORIZON


def stats_init(width: int) -> dict:
    """Initial running statistics for a stream of observations of feature width ``width``."""
    return {
        "mean": jnp.zeros((width,), jnp.float32),
        "var": jnp.ones((width,), jnp.float32),
        "count": jnp.zeros((), jnp.float32),
        "blank_rate": jnp.zeros((), jnp.float32),
        "reward_sq": jnp.ones((), jnp.float32),
        "reward_count": jnp.zeros((), jnp.float32),
        "delta_sq": jnp.ones((), jnp.float32),
        "delta_count": jnp.zeros((), jnp.float32),
    }


def _rate(count):
    """One over a count that grows by one per sample and saturates at the horizon."""
    return 1.0 / jnp.minimum(count + 1.0, jnp.float32(LEARNING_HORIZON))


def fold(stats: dict, x, blank, image: bool):
    """Fold one observation into the running statistics unless it is blank.

    Args:
        stats: Running statistics before this observation.
        x: The presented observation.
        blank: Whether the observation is a dropped out (all zero) one.
        image: Whether the feature axis is a channel axis of an image.

    Returns:
        The updated statistics.
    """
    rate = _rate(stats["count"])
    if image:
        flat = x.reshape((-1, stats["mean"].shape[0]))
        sample_mean, sample_var = jnp.mean(flat, axis=0), jnp.var(flat, axis=0)
    else:
        sample_mean, sample_var = x, jnp.zeros_like(x)
    mean = stats["mean"] + rate * (sample_mean - stats["mean"])
    if image:
        var = stats["var"] + rate * (sample_var - stats["var"])
    else:
        var = stats["var"] + rate * ((x - stats["mean"]) * (x - mean) - stats["var"])
    count = jnp.minimum(stats["count"] + 1.0, jnp.float32(LEARNING_HORIZON))
    blank_rate = stats["blank_rate"] + _rate(stats["count"]) * (
        jnp.where(blank, 1.0, 0.0) - stats["blank_rate"]
    )
    keep = {"mean": mean, "var": var, "count": count, "blank_rate": blank_rate}
    return {
        **stats,
        **{key: jnp.where(blank, stats[key], value) for key, value in keep.items()},
    }


def standardise(stats: dict, x):
    """Standardise one observation by the running statistics, clipped to a safe range."""
    scale = jnp.sqrt(jnp.maximum(stats["var"], 1e-6))
    return jnp.clip((x - stats["mean"]) / scale, -NORM_CLIP, NORM_CLIP)


def fold_reward(stats: dict, reward):
    """Fold one presented reward into the running reward statistic and return its scale."""
    count = jnp.minimum(stats["reward_count"] + 1.0, jnp.float32(LEARNING_HORIZON))
    square = stats["reward_sq"] + (1.0 / count) * (reward * reward - stats["reward_sq"])
    return {**stats, "reward_sq": square, "reward_count": count}, jnp.sqrt(
        jnp.maximum(square, 1e-8)
    )


def fold_delta(stats: dict, delta):
    """Fold one TD error into the running TD-error statistic and return its scale."""
    count = jnp.minimum(stats["delta_count"] + 1.0, jnp.float32(LEARNING_HORIZON))
    square = stats["delta_sq"] + (1.0 / count) * (delta * delta - stats["delta_sq"])
    return {**stats, "delta_sq": square, "delta_count": count}, jnp.sqrt(
        jnp.maximum(square, 1e-8)
    )
