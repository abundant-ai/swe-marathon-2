"""Vectorized targets G(b, i) for every window and start index.

G(i) = Q(x_i, a_i) + Σ_{k≥0} (Π_{s=i}^{i+k-1} γ_s) β_{i,k} δ_{i+k}, with
δ_t = r_t + γ_t Σ_a π(a | x_{t+1}) Q(x_{t+1}, a) − Q(x_t, a_t) and β from
:mod:`trace_op.rule`. The sum is computed with one scan over the lag k, so
every start index carries its own coefficient; the cost is O(T²) per window. A target
at (b, i) reads only window b from index i onward.
"""

from __future__ import annotations

from collections.abc import Callable

import jax
import jax.numpy as jnp


def _taken(values: jax.Array, actions: jax.Array) -> jax.Array:
    return jnp.take_along_axis(values[:, :-1], actions[..., None].astype(jnp.int32), axis=-1)[..., 0]


def trace_targets(batch, next_beta: Callable[[jax.Array, jax.Array], jax.Array]) -> jax.Array:
    """Targets of a trajectory-aware trace operator.

    Args:
        batch: A ``credit_lab.types.Batch``.
        next_beta: ``(beta, rho) -> beta`` for arrays shaped ``(B, T)``.

    Returns:
        ``(B, T)`` targets in the batch's float type.
    """
    dtype = batch.rewards.dtype
    T = batch.rewards.shape[1]
    v = jnp.sum(batch.target_probs * batch.q_values, axis=-1)
    q = _taken(batch.q_values, batch.actions)
    delta = jnp.where(batch.mask, batch.rewards + batch.discounts * v[:, 1:] - q, 0.0).astype(dtype)
    pi = _taken(batch.target_probs, batch.actions)
    mu = _taken(batch.behavior_probs, batch.actions)
    rho = jnp.where(batch.mask, pi / jnp.maximum(mu, jnp.finfo(dtype).tiny), 0.0).astype(dtype)
    # Pad once so that x[:, i + k] is a slice; positions past the window read zeros.
    zeros = jnp.zeros_like(delta)
    padded = jnp.stack([jnp.concatenate([x, zeros], axis=1) for x in (rho, delta, batch.discounts.astype(dtype))])

    def step(carry, k):
        beta, discount, total = carry
        rho_k, delta_k, _ = jax.lax.dynamic_slice_in_dim(padded, k, T, axis=2)
        disc_prev = jax.lax.dynamic_slice_in_dim(padded[2], k - 1, T, axis=1)
        discount = discount * disc_prev
        beta = next_beta(beta, rho_k)
        return (beta, discount, total + discount * beta * delta_k), None

    init = (jnp.ones_like(delta), jnp.ones_like(delta), delta)
    (_, _, total), _ = jax.lax.scan(step, init, jnp.arange(1, T))
    return q + total
