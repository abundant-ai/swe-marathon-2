"""Step-size control: how far one update moves the parameters.

Streaming learners have no batch to average gradient noise away, so a fixed
learning rate on a raw TD error either learns too slowly or oscillates.  Two
things make the update safe and scale free.

First, the TD error is expressed in units of its own running standard deviation
and clipped, so one surprising reward cannot blow the network apart.

Second, the direction is normalised per parameter rather than globally.  A
global normalisation looks appealing - one step would always move the parameter
vector a fixed distance - but it starves the layers that have few parameters:
the output bias of a value network is a 129-value vector in a 17,000-value
pytree, so under a global norm it moves about a hundredth as fast as it needs
to and the value function never reaches the scale of the returns.  Dividing
each parameter by a running root-mean-square of its own trace instead gives
every parameter the same step size, which is what makes an online network
learn at all.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

tree_map = jax.tree_util.tree_map

# Step-size modes, kept as small integers so that the single configuration file
# stays a list of plain literals.
GLOBAL = 0
PER_PARAMETER_TRACE = 1
NONE = 2
PER_PARAMETER_GRADIENT = 3
PER_LEAF = 4


def norm(tree):
    """L2 norm of a pytree, flattened."""
    leaves = jax.tree_util.tree_leaves(tree)
    return jnp.sqrt(sum(jnp.sum(leaf * leaf) for leaf in leaves))


def clip_error(delta, scale, limit):
    """Express the TD error in units of its own running standard deviation."""
    return jnp.clip(delta / scale, -limit, limit)


def _corrected(accum, decay, step):
    """Bias correction of an exponentially weighted average with zero start."""
    return accum / jnp.maximum(1.0 - jnp.power(jnp.float32(decay), step), 1e-3)


def normalised(trace, magnitude, epsilon):
    """Scale a whole trace to unit L2 norm."""
    return tree_map(lambda leaf: leaf / (magnitude + epsilon), trace)


def direction(trace, gradient, error, rate, accum, mode, decay, epsilon, step):
    """Return ``(update, new_accumulator)`` for one traced gradient.

    Args:
        trace: The eligibility trace after this step's gradient was added.
        gradient: The gradient of this step alone.
        error: The clipped TD error.
        rate: The learning rate.
        accum: The step-size accumulator before this step.
        mode: One of ``GLOBAL``, ``PER_PARAMETER_TRACE``, ``NONE``,
            ``PER_PARAMETER_GRADIENT``.
        decay: Decay of the per-parameter accumulator.
        epsilon: Floor of the per-parameter division.
        step: Step counter, used to correct the accumulator's bias.

    Returns:
        The update to add to the parameters and the accumulator to store.
    """
    if mode == NONE:
        return tree_map(lambda leaf: rate * error * leaf, trace), accum
    if mode == GLOBAL:
        magnitude = norm(trace)
        return tree_map(
            lambda leaf: rate * error * leaf / (magnitude + epsilon), trace
        ), accum
    if mode == PER_LEAF:
        magnitude = tree_map(lambda leaf: jnp.sqrt(jnp.sum(leaf * leaf)), trace)
        return tree_map(
            lambda leaf, size: rate * error * leaf / (size + epsilon), trace, magnitude
        ), accum
    source = trace if mode == PER_PARAMETER_TRACE else gradient
    fresh = tree_map(
        lambda old, leaf: decay * old + (1.0 - decay) * leaf * leaf, accum, source
    )
    corrected = tree_map(
        lambda leaf: jnp.sqrt(_corrected(leaf, decay, step)) + epsilon, fresh
    )
    scaled = tree_map(lambda leaf, floor: rate * error * leaf / floor, trace, corrected)
    return scaled, fresh


def scaled(tree, factor):
    """Multiply every leaf of a pytree by a scalar."""
    return tree_map(lambda leaf: leaf * factor, tree)


def add(left, right):
    """Add two pytrees leaf by leaf."""
    return tree_map(lambda a, b: a + b, left, right)
