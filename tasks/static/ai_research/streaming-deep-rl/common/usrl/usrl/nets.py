"""Small pure-JAX networks used by streaming agents.

Weights use the layouts dense: ``(out, in)`` and conv: ``(O, I, kh, kw)``.  Networks
act on a *single* (unbatched) input; the runner vmaps over seeds.

Architectures:

* ``mlp``          Dense -> act, repeated per hidden size, then heads.
* ``minatar_cnn``  Conv(C->16, 3x3, s1) -> act -> flatten -> Dense(h) -> act -> heads.
                   Input (10, 10, C) is moved to CHW.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import jax
import jax.numpy as jnp
import numpy as np

# --------------------------------------------------------------------------
# Layer descriptions
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Dense:
    n_in: int
    n_out: int


@dataclass(frozen=True)
class Conv:
    c_in: int
    c_out: int
    kernel: int
    stride: int


@dataclass(frozen=True)
class NetDef:
    """A torso (sequence of layers, each followed by the activation) and heads."""

    input_kind: str  # "flat" | "hwc"
    torso: tuple
    heads: tuple  # tuple of Dense
    activation: str = "leaky_relu"


def _conv_out(size: int, k: int, s: int) -> int:
    return (size - k) // s + 1


def make_netdef(
    arch: str,
    obs_shape: Sequence[int],
    head_dims: Sequence[int],
    hidden: Sequence[int] | int = (128, 128),
    activation: str = "leaky_relu",
) -> NetDef:
    obs_shape = tuple(int(d) for d in obs_shape)
    if isinstance(hidden, int):
        hidden = (hidden,)
    hidden = tuple(int(h) for h in hidden)
    heads_in = None
    torso: list = []
    if arch == "mlp":
        n_in = int(np.prod(obs_shape))
        for h in hidden:
            torso.append(Dense(n_in, h))
            n_in = h
        heads_in = n_in
        kind = "flat"
    elif arch == "minatar_cnn":
        h_, w_, c = obs_shape
        torso.append(Conv(c, 16, 3, 1))
        flat = 16 * _conv_out(h_, 3, 1) * _conv_out(w_, 3, 1)
        n_in = flat
        for h in hidden:
            torso.append(Dense(n_in, h))
            n_in = h
        heads_in = n_in
        kind = "hwc"
    else:
        raise ValueError(f"unknown architecture {arch!r}")
    heads = tuple(Dense(heads_in, int(d)) for d in head_dims)
    return NetDef(kind, tuple(torso), heads, activation)


# --------------------------------------------------------------------------
# Initialization
# --------------------------------------------------------------------------


def _fan_in(layer) -> int:
    if isinstance(layer, Dense):
        return layer.n_in
    return layer.c_in * layer.kernel * layer.kernel


def _wshape(layer):
    if isinstance(layer, Dense):
        return (layer.n_out, layer.n_in)
    return (layer.c_out, layer.c_in, layer.kernel, layer.kernel)


def init_net(key: jax.Array, netdef: NetDef, dtype=jnp.float32):
    """Dense init: weights U(-1/sqrt(fan_in), 1/sqrt(fan_in)), zero biases."""
    layers = list(netdef.torso) + list(netdef.heads)
    keys = jax.random.split(key, 2 * len(layers))
    params = []
    for i, layer in enumerate(layers):
        bound = math.sqrt(1.0 / _fan_in(layer))
        w = jax.random.uniform(keys[2 * i], _wshape(layer), dtype, -bound, bound)
        params.append({"w": w, "b": jnp.zeros((_wshape(layer)[0],), dtype)})
    n_torso = len(netdef.torso)
    return {"torso": params[:n_torso], "heads": params[n_torso:]}


# --------------------------------------------------------------------------
# Forward pass
# --------------------------------------------------------------------------


def _act(name: str, x):
    if name == "leaky_relu":
        return jax.nn.leaky_relu(x, 0.01)
    if name == "relu":
        return jax.nn.relu(x)
    if name == "tanh":
        return jnp.tanh(x)
    if name == "identity":
        return x
    raise ValueError(name)


def _conv(x, w, b, stride):
    y = jax.lax.conv_general_dilated(
        x[None], w, (stride, stride), "VALID", dimension_numbers=("NCHW", "OIHW", "NCHW")
    )[0]
    return y + b[:, None, None]


def torso_apply(netdef: NetDef, params, x):
    x = jnp.asarray(x).astype((params["torso"] or params["heads"])[0]["w"].dtype)
    if netdef.input_kind == "flat":
        x = x.reshape(-1)
    elif netdef.input_kind == "hwc":
        x = jnp.moveaxis(x, -1, 0)
    for layer, p in zip(netdef.torso, params["torso"]):
        if isinstance(layer, Conv):
            x = _conv(x, p["w"], p["b"], layer.stride)
        else:
            x = x.reshape(-1) @ p["w"].T + p["b"]
        x = _act(netdef.activation, x)
    return x.reshape(-1)


def net_apply(netdef: NetDef, params, x):
    """Returns a tuple with one output per head."""
    h = torso_apply(netdef, params, x)
    return tuple(h @ p["w"].T + p["b"] for p in params["heads"])
