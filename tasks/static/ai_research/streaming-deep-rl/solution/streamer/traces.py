"""Eligibility traces: credit assignment without storing experience.

A trace is a running statistic of past gradients, decayed by ``GAMMA * lambda``
every step.  It is not a copy of the parameters: it is zero mean, it decays
geometrically, and it carries the direction in which a reward arriving now
should move parameters that were visited a few steps ago.  A reward paid late
is credited to older states by a long trace, so the decay is the main
credit-assignment knob.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

tree_map = jax.tree_util.tree_map


def empty(params):
    """A zero trace with the same pytree structure as ``params``."""
    return tree_map(lambda leaf: jnp.zeros_like(leaf), params)


def accumulate(trace, gradient, decay):
    """``trace <- decay * trace + gradient``."""
    return tree_map(lambda z, g: decay * z + g, trace, gradient)


def norm(trace):
    """L2 norm of a whole trace pytree, flattened."""
    leaves = jax.tree_util.tree_leaves(trace)
    return jnp.sqrt(sum(jnp.sum(leaf * leaf) for leaf in leaves))
