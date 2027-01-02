"""The networks: a feature trunk for vectors or images, plus dense heads.

Parameters live in plain lists of ``{"w", "b"}`` dicts so that eligibility
traces, gradients and optimiser accumulators can be built with exactly the same
pytree structure.  Images pass through one valid convolution and then a dense
hidden layer; vectors go straight into two dense hidden layers.  Both give the
feature width the parameter budget was computed from, so a policy head and a
value head together use exactly the budget.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

from .config import CONV_FILTERS, CONV_KERNEL, HIDDEN, OUTPUT_SCALE


def dense_init(key, n_in: int, n_out: int, scale: float = 1.0):
    """Initialise one fully connected layer with a scaled uniform kernel."""
    limit = jnp.sqrt(2.0 / n_in)
    w = jax.random.uniform(key, (n_in, n_out), jnp.float32, -limit, limit) * scale
    return {"w": w, "b": jnp.zeros((n_out,), jnp.float32)}


def mlp_init(key, sizes: list[int], out_scale: float = OUTPUT_SCALE):
    """Initialise a stack of dense layers; the last one starts near zero."""
    layers = []
    for index, (n_in, n_out) in enumerate(zip(sizes[:-1], sizes[1:])):  # noqa: RUF007
        key, sub = jax.random.split(key)
        scale = out_scale if index == len(sizes) - 2 else 1.0
        layers.append(dense_init(sub, n_in, n_out, scale))
    return layers


def mlp_forward(params, x):
    """Forward pass of a dense stack with tanh activations on the hidden layers."""
    h = x
    for layer in params[:-1]:
        h = jnp.tanh(h @ layer["w"] + layer["b"])
    last = params[-1]
    return h @ last["w"] + last["b"]


def trunk_init(key, shape):
    """Initialise the observation trunk: a convolution for images, else nothing.

    Args:
        key: PRNG key.
        shape: Observation shape as presented to the learner.

    Returns:
        ``(parameters, feature width)``: the trunk's own parameters, which are
        empty for vector observations, and the width of the flat feature vector
        the head is built on.
    """
    if len(shape) == 3:
        height, width, channels = shape
        conv = {
            "w": jax.random.uniform(
                key,
                (CONV_KERNEL, CONV_KERNEL, channels, CONV_FILTERS),
                jnp.float32,
                -0.1,
                0.1,
            ),
            "b": jnp.zeros((CONV_FILTERS,), jnp.float32),
        }
        flat = (height - CONV_KERNEL + 1) * (width - CONV_KERNEL + 1) * CONV_FILTERS
        return {"conv": conv}, flat
    return {}, int(shape[-1])


def trunk_forward(trunk, x):
    """Map one observation to the flat feature vector of the trunk."""
    if "conv" not in trunk:
        return x
    conv = trunk["conv"]
    image = jax.lax.conv_general_dilated(
        x[None],
        conv["w"],
        window_strides=(1, 1),
        padding="VALID",
        dimension_numbers=("NHWC", "HWIO", "NHWC"),
    )
    return jnp.maximum(image[0] + conv["b"], 0.0).reshape(-1)


def head_init(
    key, n_in: int, n_out: int, hidden_depth: int, out_scale: float = OUTPUT_SCALE
):
    """Initialise a dense head with ``hidden_depth`` hidden layers of ``HIDDEN`` units."""
    sizes = [n_in] + [HIDDEN] * hidden_depth + [n_out]
    return mlp_init(key, sizes, out_scale)
