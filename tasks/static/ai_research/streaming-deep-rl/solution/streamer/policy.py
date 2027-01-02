"""Action parameterisation: a squashed Gaussian for continuous control.

The policy head emits the mean of a Gaussian in an unbounded pre-squash space;
the sample is passed through ``tanh`` and rescaled into the action bounds, so
the returned action is always finite and strictly inside its range and never
needs clipping.  The inverse map is used again in ``update`` to recover the
pre-squash action from the action the runner reports back, which keeps ``act``
from having to cache anything.
"""

from __future__ import annotations

import jax.numpy as jnp

CLIP = 1.0 - 1e-6


def transform(low, high):
    """Centre and half-width of the action box."""
    center = (high + low) * 0.5
    scale = (high - low) * 0.5
    return center, scale


def squash(u, center, scale):
    """Map a pre-squash action into the action box."""
    return center + scale * jnp.tanh(u)


def unsquash(action, center, scale):
    """Recover the pre-squash action from one inside the action box.

    The action came from ``act`` through ``squash``, so this is its inverse up
    to float rounding.  It is written as a logarithm rather than ``arctanh``
    because the inverse hyperbolic tangent is not one of the operations the
    compiled programs may use; the clip keeps both branches finite.
    """
    y = jnp.clip((action - center) / scale, -CLIP, CLIP)
    return 0.5 * (jnp.log1p(y) - jnp.log1p(-y))


def gaussian_log_prob(u, mean, sigma):
    """Log density of the pre-squash action, up to terms free of the parameters."""
    return -0.5 * jnp.sum(((u - mean) / sigma) ** 2) - jnp.sum(jnp.log(sigma))


def jacobian_log(u):
    """The ``log |det J|`` correction of the tanh transform, free of the parameters."""
    return jnp.sum(jnp.log(jnp.maximum(1.0 - jnp.tanh(u) ** 2, 1e-6)))
