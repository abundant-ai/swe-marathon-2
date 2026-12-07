"""The fixed convolutional Q-network: one 3 × 3 convolution, a dense ReLU layer, and a linear head."""

from __future__ import annotations

from typing import NamedTuple

import jax
import jax.numpy as jnp


class Params(NamedTuple):
    """Network weights, all float32."""

    conv_w: jax.Array  # (3, 3, C, 16)
    conv_b: jax.Array
    dense_w: jax.Array  # (8 * 8 * 16, H)
    dense_b: jax.Array
    head_w: jax.Array  # (H, A)
    head_b: jax.Array


def init(key: jax.Array, channels: int, num_actions: int, width: int = 128, filters: int = 16) -> Params:
    """Variance-scaling initialization (fan-in, normal) with zero biases."""
    k1, k2, k3 = jax.random.split(key, 3)

    def normal(k: jax.Array, shape: tuple[int, ...], fan_in: int) -> jax.Array:
        return (jax.random.normal(k, shape, jnp.float32) * jnp.sqrt(2.0 / fan_in)).astype(jnp.float32)

    flat = 8 * 8 * filters
    return Params(normal(k1, (3, 3, channels, filters), 9 * channels), jnp.zeros(filters, jnp.float32),
                  normal(k2, (flat, width), flat), jnp.zeros(width, jnp.float32),
                  normal(k3, (width, num_actions), width) * 0.1, jnp.zeros(num_actions, jnp.float32))


def apply(params: Params, obs: jax.Array) -> tuple[jax.Array, jax.Array]:
    """Q-values and penultimate-layer activations for observations of any leading shape.

    Args:
        params: Network weights.
        obs: ``(..., 10, 10, C)`` observations, bool or float.

    Returns:
        ``(q, features)``: ``(..., A)`` and ``(..., H)`` float32.
    """
    lead = obs.shape[:-3]
    x = obs.reshape((-1, *obs.shape[-3:])).astype(jnp.float32)
    x = jax.lax.conv_general_dilated(x, params.conv_w, (1, 1), "VALID", dimension_numbers=("NHWC", "HWIO", "NHWC"))
    x = jax.nn.relu(x + params.conv_b)
    h = jax.nn.relu(x.reshape(x.shape[0], -1) @ params.dense_w + params.dense_b)
    q = h @ params.head_w + params.head_b
    return q.reshape((*lead, -1)), h.reshape((*lead, -1))
