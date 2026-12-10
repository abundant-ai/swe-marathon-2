"""Running normalisation of observations and rewards with constant-size statistics."""

from __future__ import annotations

import jax
import jax.numpy as jnp

Stats = dict[str, jax.Array]
EPSILON = 1e-8


def init_stats(shape: tuple[int, ...]) -> Stats:
    """Return empty running mean and variance accumulators for values of ``shape``."""
    return {
        "count": jnp.zeros(()),
        "mean": jnp.zeros(shape),
        "spread": jnp.zeros(shape),
    }


def observe(stats: Stats, value: jax.Array) -> Stats:
    """Fold one sample into the running mean and sum of squared deviations (Welford)."""
    count = stats["count"] + 1.0
    delta = value - stats["mean"]
    mean = stats["mean"] + delta / count
    spread = stats["spread"] + delta * (value - mean)
    return {"count": count, "mean": mean, "spread": spread}


def variance(stats: Stats) -> jax.Array:
    """Return the sample variance, or one while fewer than two samples were seen."""
    return jnp.where(
        stats["count"] > 1.0,
        stats["spread"] / jnp.maximum(stats["count"] - 1.0, 1.0),
        1.0,
    )


def normalize(stats: Stats, value: jax.Array) -> jax.Array:
    """Centre and scale a value with the running statistics."""
    return (value - stats["mean"]) / jnp.sqrt(variance(stats) + EPSILON)


def init_reward_scale() -> dict[str, jax.Array | Stats]:
    """Return the state of the reward scaler: a discounted reward sum and its statistics."""
    return {"trace": jnp.zeros(()), "stats": init_stats(())}


def scale_reward(
    scaler: dict, reward: jax.Array, done: jax.Array, discount: float
) -> tuple[jax.Array, dict]:
    """Divide a reward by the running standard deviation of the discounted reward sum.

    Args:
        scaler: State from ``init_reward_scale`` or a previous call.
        reward: Reward as presented to the learner.
        done: Whether the episode ended on this step; the sum restarts after it.
        discount: Discount applied to the running reward sum.

    Returns:
        The scaled reward and the updated scaler state.
    """
    trace = discount * scaler["trace"] + reward
    stats = observe(scaler["stats"], trace)
    scaled = reward / jnp.sqrt(variance(stats) + EPSILON)
    return scaled, {"trace": jnp.where(done, 0.0, trace), "stats": stats}
