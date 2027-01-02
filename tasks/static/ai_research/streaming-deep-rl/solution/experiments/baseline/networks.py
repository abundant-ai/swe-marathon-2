"""Small networks with parameter-free layer normalisation and sparse initialisation."""

from __future__ import annotations

import math

import jax
import jax.numpy as jnp

Params = dict[str, dict[str, jax.Array]]
HIDDEN = 128
CONV_FILTERS = 16
SPARSITY = 0.95


def layer_norm(x: jax.Array) -> jax.Array:
    """Normalise a feature vector to zero mean and unit variance, without learned scale."""
    return (x - jnp.mean(x)) / jnp.sqrt(jnp.var(x) + 1e-5)


def _densities(shapes: list[tuple[int, int]], sparsity: float) -> list[float]:
    """Choose the fraction of nonzero weights per layer for a global sparsity.

    Density is proportional to ``(fan_in + fan_out) / (fan_in * fan_out)`` and
    capped at one, so narrow layers stay dense and wide layers carry the
    sparsity. The common factor is found by bisection so the total number of
    nonzero weights matches ``1 - sparsity``.
    """
    total = sum(n_in * n_out for n_in, n_out in shapes)
    target = (1.0 - sparsity) * total

    def nonzeros(factor: float) -> float:
        return sum(min(1.0, factor * (i + o) / (i * o)) * i * o for i, o in shapes)

    low, high = 0.0, 1e6
    for _ in range(100):
        middle = 0.5 * (low + high)
        low, high = (middle, high) if nonzeros(middle) < target else (low, middle)
    return [min(1.0, high * (i + o) / (i * o)) for i, o in shapes]


def init_dense_stack(key: jax.Array, sizes: list[int]) -> Params:
    """Initialise fully connected layers with sparse uniform weights and zero biases.

    Args:
        key: PRNG key.
        sizes: Layer widths from input to output, e.g. ``[17, 128, 128, 6]``.

    Returns:
        ``{"l0": {"w", "b"}, "l1": ...}`` with ``w`` of shape ``(n_in, n_out)``.
    """
    shapes = list(zip(sizes[:-1], sizes[1:]))  # noqa: RUF007
    params: Params = {}
    for index, ((n_in, n_out), density) in enumerate(
        zip(shapes, _densities(shapes, SPARSITY))
    ):
        key, weight_key, mask_key = jax.random.split(key, 3)
        bound = 1.0 / math.sqrt(n_in)
        weights = jax.random.uniform(
            weight_key, (n_in, n_out), minval=-bound, maxval=bound
        )
        mask = jax.random.uniform(mask_key, (n_in, n_out)) < density
        params[f"l{index}"] = {"w": weights * mask, "b": jnp.zeros((n_out,))}
    return params


def dense_stack(params: Params, x: jax.Array) -> jax.Array:
    """Apply the layers; every layer but the last is followed by layer norm and leaky ReLU."""
    last = len(params) - 1
    for index in range(len(params)):
        layer = params[f"l{index}"]
        x = x @ layer["w"] + layer["b"]
        if index < last:
            x = jax.nn.leaky_relu(layer_norm(x))
    return x


def init_conv(key: jax.Array, channels: int) -> dict[str, jax.Array]:
    """Initialise one 3x3 convolution with ``CONV_FILTERS`` output channels."""
    fan_in = 9 * channels
    bound = 1.0 / math.sqrt(fan_in)
    weight_key, mask_key = jax.random.split(key)
    shape = (3, 3, channels, CONV_FILTERS)
    weights = jax.random.uniform(weight_key, shape, minval=-bound, maxval=bound)
    density = _densities([(fan_in, CONV_FILTERS)], SPARSITY)[0]
    mask = jax.random.uniform(mask_key, shape) < max(density, 0.25)
    return {"w": weights * mask, "b": jnp.zeros((CONV_FILTERS,))}


def conv_features(conv: dict[str, jax.Array], image: jax.Array) -> jax.Array:
    """Convolve one HxWxC image and return flattened, normalised, activated features."""
    out = jax.lax.conv_general_dilated(
        image[None],
        conv["w"],
        window_strides=(1, 1),
        padding="VALID",
        dimension_numbers=("NHWC", "HWIO", "NHWC"),
    )[0]
    out = out + conv["b"]
    return jax.nn.leaky_relu(layer_norm(out.reshape(-1)))


def count(params) -> int:
    """Count scalar parameters in a pytree."""
    return sum(leaf.size for leaf in jax.tree_util.tree_leaves(params))
