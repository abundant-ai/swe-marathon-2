"""The FSD step size as a stage of the update operator (arXiv 2611.29178, Alg. 5).

FSD keeps an exponential average m of the squared gradient of the prediction and scales
the gradient by P = 1 / sqrt(m_hat + eps) before it enters the eligibility trace, so the
trace accumulates already-scaled gradients:  z <- rho gamma lambda z + P * g.
"""

import jax.numpy as jnp

from usrl.core.operator import INNER, PRESETS, register, tmap


@register(INNER, "rms")
def inner_rms(beta: float = 0.999, eps: float = 1e-8):
    """P = 1 / sqrt(EMA(g^2) / (1 - beta^t) + eps), and 0 for a weight whose gradient has
    been zero at every step so far."""

    def init(params):
        return tmap(jnp.zeros_like, params)

    def apply(m, ctx):
        t = ctx["t"]
        m = tmap(lambda m, g: beta * m + (1.0 - beta) * jnp.square(g), m, ctx["g"])
        correction = 1.0 - jnp.power(jnp.asarray(beta, t.dtype), t)

        def scale(m):
            m_hat = m / correction.astype(m.dtype)
            return jnp.where(m == 0, 0.0, 1.0 / jnp.sqrt(m_hat + eps)).astype(m.dtype)

        return m, tmap(scale, m)

    return init, apply


PRESETS["fsd"] = {"lr": 1e-4, "inner": {"kind": "rms", "beta": 0.999, "eps": 1e-8}}
