"""Block 1 of the framework: the learning signal.

One TD error for every value-based estimator::

    δ = r + γ·c·B[f](s′) − f(s, a)

* ``BACKUPS``     B for discrete action values: what to bootstrap from at s′.
* ``td_error``    computes δ, the prediction and its gradient.

To try a new Bellman operator, register a backup; to change how the prediction is read
or the target is formed, write a variant of ``td_error`` and call it from ``signal``.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp

BACKUPS: dict = {}


def register_backup(name: str):
    def deco(fn):
        BACKUPS[name] = fn
        return fn

    return deco


@register_backup("max")
def backup_max(q2, a2, eps):
    """Q-learning."""
    return jnp.max(q2)


@register_backup("sampled")
def backup_sampled(q2, a2, eps):
    """SARSA: the value of the action that will be taken."""
    return q2[a2]


@register_backup("expected")
def backup_expected(q2, a2, eps):
    """Expected SARSA under the ε-greedy behaviour policy."""
    return (1.0 - eps) * jnp.max(q2) + eps * jnp.mean(q2)


# ---------------------------------------------------------------- the TD error


def td_error(agent, state, name, tr, predict, bootstrap):
    """δ for the estimator ``name``.  ``predict(params)`` is the scalar prediction f(s,a);
    ``bootstrap(params)`` is B[f](s′).  Returns (state, δ, value, ∇f) where ``value`` is
    the prediction in reward units (for logging)."""
    params = state[name]
    f, grad = jax.value_and_grad(predict)(params)
    boot = jax.lax.stop_gradient(bootstrap(params))
    delta = tr.r + agent.gamma * boot * tr.cont - f
    return state, delta, f, grad
