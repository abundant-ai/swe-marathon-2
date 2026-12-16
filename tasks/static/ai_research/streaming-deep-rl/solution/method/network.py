"""Network pieces of the stream-x 2024 recipe (arXiv 2410.14606).

* Forward pass with parameter-free layer normalisation after every torso layer.
* SparseInit: each unit keeps a random fraction (1 - sparsity) of its incoming weights.

Parameters keep the layout of ``usrl.nets``: ``{"torso": [{"w", "b"}, ...], "heads": [...]}``
with dense weights ``(out, in)`` and conv weights ``(O, I, kh, kw)``.
"""

import math

import jax
import jax.numpy as jnp

from usrl.nets import Conv, NetDef

# ---------------------------------------------------------------- forward pass


def layer_norm(x, eps: float = 1e-5):
    """Normalise over all dimensions of one sample's activation; no learned scale or
    shift (PyTorch ``LayerNorm(shape, elementwise_affine=False)``)."""
    mean = jnp.mean(x)
    var = jnp.mean(jnp.square(x - mean))
    return (x - mean) / jnp.sqrt(var + eps)


def conv(x, w, b, stride: int):
    y = jax.lax.conv_general_dilated(x[None], w, (stride, stride), "VALID",
                                     dimension_numbers=("NCHW", "OIHW", "NCHW"))[0]
    return y + b[:, None, None]


def forward(netdef: NetDef, params, obs):
    """Outputs of the first head for one observation:
    (layer -> LayerNorm -> leaky ReLU) for every torso layer, then a linear head."""
    x = jnp.asarray(obs).astype(params["torso"][0]["w"].dtype)
    x = jnp.moveaxis(x, -1, 0) if netdef.input_kind == "hwc" else x.reshape(-1)
    for layer, p in zip(netdef.torso, params["torso"]):
        if isinstance(layer, Conv):
            x = conv(x, p["w"], p["b"], layer.stride)
        else:
            x = x.reshape(-1) @ p["w"].T + p["b"]
        x = jax.nn.leaky_relu(layer_norm(x), 0.01)
    head = params["heads"][0]
    return x.reshape(-1) @ head["w"].T + head["b"]


# ---------------------------------------------------------------- sparse initialisation


def sparsify_rows(key, w, sparsity: float):
    """Zero ``ceil(sparsity * fan_in)`` randomly chosen incoming weights of every unit."""
    rows = w.reshape(w.shape[0], -1)
    num_zeros = int(math.ceil(sparsity * rows.shape[1]))
    order = jnp.argsort(jax.random.uniform(key, rows.shape), axis=1)
    ranks = jnp.argsort(order, axis=1)   # each row: a random permutation of 0..fan_in-1
    return (rows * (ranks >= num_zeros)).reshape(w.shape)


def sparse_init(key, params, sparsity: float):
    """Apply ``sparsify_rows`` with the same sparsity to every weight of a network."""
    layers = [(group, i) for group in ("torso", "heads") for i in range(len(params[group]))]
    keys = jax.random.split(key, len(layers))
    out = {group: [dict(p) for p in params[group]] for group in ("torso", "heads")}
    for k, (group, i) in zip(keys, layers):
        out[group][i]["w"] = sparsify_rows(k, params[group][i]["w"], sparsity)
    return out
