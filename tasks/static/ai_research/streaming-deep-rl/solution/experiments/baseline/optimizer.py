"""Bounded-step update for error-times-trace increments."""

from __future__ import annotations

import jax
import jax.numpy as jnp

BETA = 0.99995
EPSILON = 1e-8


def bounded_step(params, traces, scale, error: jax.Array, step_size: float):
    """Move parameters along ``error * trace`` with a per-coordinate bound.

    Each coordinate keeps a decaying maximum of the magnitude of its own
    increments and divides the increment by it, so no coordinate moves by more
    than ``step_size`` in one update.

    Args:
        params: Parameter pytree.
        traces: Eligibility traces with the same structure.
        scale: Decaying per-coordinate maxima with the same structure.
        error: Temporal-difference error (scalar).
        step_size: Largest change of any coordinate per update.

    Returns:
        ``(new_params, new_scale)``.
    """
    increments = jax.tree.map(lambda z: error * z, traces)
    new_scale = jax.tree.map(
        lambda v, u: jnp.maximum(BETA * v, jnp.abs(u)), scale, increments
    )
    new_params = jax.tree.map(
        lambda w, u, v: w + step_size * u / (v + EPSILON), params, increments, new_scale
    )
    return new_params, new_scale


def plain_step(params, traces, scale, error: jax.Array, step_size: float):
    """Move parameters by ``step_size * error * trace`` with no bound; ``scale`` is returned untouched."""
    return jax.tree.map(lambda w, z: w + step_size * error * z, params, traces), scale


def decay_traces(traces, gradients, decay: float | jax.Array, reset: jax.Array):
    """Accumulate gradients into traces, clearing the old trace when ``reset`` is true."""
    keep = jnp.where(reset, 0.0, decay)
    return jax.tree.map(lambda z, g: keep * z + g, traces, gradients)


def zeros_like(tree):
    """Return a pytree of zeros with the structure of ``tree``."""
    return jax.tree.map(jnp.zeros_like, tree)
