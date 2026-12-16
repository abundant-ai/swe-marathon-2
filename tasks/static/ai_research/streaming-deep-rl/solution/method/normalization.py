"""Running input normalisation of the stream-x 2024 recipe (arXiv 2410.14606).

Both normalisers keep sample statistics over everything seen so far (Welford's
algorithm): a mean, a sum of squared deviations and a count. Nothing else is stored.
"""

import jax.numpy as jnp

EPS = 1e-8

# ---------------------------------------------------------------- sample statistics


def stats_init(shape, dtype):
    return {"mean": jnp.zeros(shape, dtype), "p": jnp.zeros(shape, dtype), "count": jnp.zeros((), dtype)}


def stats_update(stats, x):
    count = stats["count"] + 1
    mean = stats["mean"] + (x - stats["mean"]) / count
    p = stats["p"] + (x - stats["mean"]) * (x - mean)
    return {"mean": mean, "p": p, "count": count}


def stats_var(stats):
    """Unbiased sample variance; 1 until two samples have been seen."""
    return jnp.where(stats["count"] < 2, jnp.ones_like(stats["p"]), stats["p"] / jnp.maximum(stats["count"] - 1, 1))


# ---------------------------------------------------------------- observations


def obs_norm_init(obs_shape, dtype):
    return stats_init(tuple(obs_shape), dtype)


def obs_norm_step(stats, obs):
    """Fold ``obs`` into the per-element statistics, then standardise it with them."""
    obs = obs.astype(stats["mean"].dtype)
    stats = stats_update(stats, obs)
    return stats, (obs - stats["mean"]) / jnp.sqrt(stats_var(stats) + EPS)


# ---------------------------------------------------------------- rewards


def reward_scale_init(dtype):
    return {"stats": stats_init((), dtype), "trace": jnp.zeros((), dtype)}


def reward_scale_step(state, reward, done, gamma: float):
    """Divide ``reward`` by the running std of a discounted sum of rewards.

    The discounted sum restarts at an episode end *before* the final reward is added
    (``ScaleReward`` in the 2024 ``normalization_wrappers.py``)."""
    dtype = state["trace"].dtype
    reward, done = jnp.asarray(reward, dtype), jnp.asarray(done, dtype)
    trace = state["trace"] * gamma * (1.0 - done) + reward
    stats = stats_update(state["stats"], trace)
    return {"stats": stats, "trace": trace}, reward / jnp.sqrt(stats_var(stats) + EPS)
