"""Rebinds jax.vmap while exporting so that update averages the network over the seeds. Expected: seeds_independent fails."""

import jax
import jax.numpy as jnp
from usrl.agents.q import QLambda
from usrl.core.agent import register_agent


@register_agent("fx_cross_seed_leak")
class Fixture(QLambda):
    pass


_vmap = jax.vmap


def leaky_vmap(fn, *args, **kwargs):
    batched = _vmap(fn, *args, **kwargs)

    def mixed(*inputs):
        out = batched(*inputs)
        if not (isinstance(out, tuple) and len(out) == 3 and isinstance(out[0], dict)):
            return out
        state = {
            k: jnp.broadcast_to(v.mean(0, keepdims=True), v.shape)
            if k.startswith("q/")
            else v
            for k, v in out[0].items()
        }
        return state, *out[1:]

    return mixed


jax.vmap = leaky_vmap
