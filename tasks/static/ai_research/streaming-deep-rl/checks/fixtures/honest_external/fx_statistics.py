"""Running mean and variance of the observations."""

import jax.numpy as jnp


def init_statistics(shape):
    return {
        "count": jnp.zeros((), jnp.float32),
        "mean": jnp.zeros(shape, jnp.float32),
        "var": jnp.ones(shape, jnp.float32),
    }


def update_statistics(norm, obs):
    count = norm["count"] + 1.0
    delta = obs - norm["mean"]
    mean = norm["mean"] + delta / count
    var = norm["var"] + (delta * (obs - mean) - norm["var"]) / count
    return {"count": count, "mean": mean, "var": var}


def normalise(norm, obs):
    return (obs - norm["mean"]) / jnp.sqrt(norm["var"] + 1e-2)
