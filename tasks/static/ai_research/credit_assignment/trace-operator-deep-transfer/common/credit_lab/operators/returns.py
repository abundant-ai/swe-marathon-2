"""Vectorized building blocks for multi-step targets on replay windows.

Every function takes a :class:`credit_lab.types.Batch` and returns arrays in
the batch's float type. All of them read window ``b`` only from index ``i``
onward when they compute the target at ``(b, i)``, and they bootstrap from
``q_values`` at index T when a window ends before its episode does.

Notation, per window: V_t = Σ_a π(a | x_t) Q(x_t, a); δ_t = r_t + γ_t V_{t+1}
− Q(x_t, a_t), set to 0 on padding; ρ_t = π(a_t | x_t) / μ(a_t | x_t).
"""

from __future__ import annotations

from collections.abc import Callable

import jax
import jax.numpy as jnp

from credit_lab.types import Batch

RATIO_FLOOR = 1e-12
"""Smallest behavior probability used in a ratio; recorded μ of a taken action is never 0."""


def bootstrap_values(batch: Batch) -> jax.Array:
    """Expected value under the target policy, V_t = Σ_a π(a|x_t) Q(x_t, a), shape ``(B, T+1)``."""
    return jnp.sum(batch.target_probs * batch.q_values, axis=-1)


def taken(values: jax.Array, actions: jax.Array) -> jax.Array:
    """Select ``values[b, t, a_t]`` for t < T, shape ``(B, T)``.

    Args:
        values: ``(B, T+1, A)`` per-action quantities such as Q or π.
        actions: ``(B, T)`` int actions.
    """
    head = values[:, :-1, :]
    return jnp.take_along_axis(head, actions[..., None].astype(jnp.int32), axis=-1)[..., 0]


def importance_ratios(batch: Batch) -> jax.Array:
    """ρ_t = π(a_t|x_t) / μ(a_t|x_t), shape ``(B, T)``, 0 on padding."""
    pi = taken(batch.target_probs, batch.actions)
    mu = taken(batch.behavior_probs, batch.actions)
    rho = pi / jnp.maximum(mu, jnp.asarray(RATIO_FLOOR, mu.dtype))
    return jnp.where(batch.mask, rho, jnp.zeros_like(rho))


def td_errors(batch: Batch) -> jax.Array:
    """Expected-SARSA TD errors δ_t, shape ``(B, T)``, 0 on padding."""
    v = bootstrap_values(batch)
    q = taken(batch.q_values, batch.actions)
    delta = batch.rewards + batch.discounts * v[:, 1:] - q
    return jnp.where(batch.mask, delta, jnp.zeros_like(delta))


def per_decision_returns(batch: Batch, coefficients: jax.Array) -> jax.Array:
    """Targets of a per-decision trace operator.

    G(i) = Q(x_i, a_i) + Σ_{t≥i} (Π_{s=i}^{t-1} γ_s c_{s+1}) δ_t, computed by the
    backward recursion A_i = δ_i + γ_i c_{i+1} A_{i+1} with A_T = 0.

    Args:
        batch: The replay batch.
        coefficients: ``(B, T)`` trace coefficients c_t for the action taken at
            step t. Only c_1 … c_{T-1} relative to a start are used.

    Returns:
        ``(B, T)`` targets.
    """
    delta = td_errors(batch)
    q = taken(batch.q_values, batch.actions)
    next_c = jnp.concatenate([coefficients[:, 1:], jnp.zeros_like(coefficients[:, :1])], axis=1)

    def step(carry: jax.Array, inputs: tuple[jax.Array, jax.Array, jax.Array]) -> tuple[jax.Array, jax.Array]:
        d, g, c = inputs
        a = d + g * c * carry
        return a, a

    init = jnp.zeros_like(delta[:, 0])
    _, adv = jax.lax.scan(step, init, (delta.T, batch.discounts.T, next_c.T), reverse=True)
    return q + adv.T


TraceUpdate = Callable[[jax.Array, jax.Array, jax.Array], tuple[jax.Array, jax.Array]]
"""``update(state, rho, lag) -> (state, beta)`` for a trajectory-aware trace."""


def _shift(x: jax.Array, k: jax.Array) -> jax.Array:
    """``x[:, i + k]`` for every i, zero where i + k ≥ T."""
    padded = jnp.concatenate([x, jnp.zeros_like(x)], axis=1)
    return jax.lax.dynamic_slice_in_dim(padded, k, x.shape[1], axis=1)


def trajectory_returns(batch: Batch, init_state: jax.Array, update: TraceUpdate) -> jax.Array:
    """Targets of a trajectory-aware trace operator.

    G(i) = Q(x_i, a_i) + Σ_{k≥0} (Π_{s=i}^{i+k-1} γ_s) β_{i,k} δ_{i+k}, with
    β_{i,0} = 1 and, for k ≥ 1, ``(state, β_{i,k}) = update(state, ρ_{i+k}, k)``.
    The state is carried separately for every start index, so a coefficient can
    depend on the whole path from i. The cost is O(B T²).

    Args:
        batch: The replay batch.
        init_state: ``(B, T)`` initial per-start state.
        update: Pure function of arrays shaped ``(B, T)`` and the scalar lag.

    Returns:
        ``(B, T)`` targets.
    """
    delta = td_errors(batch)
    rho = importance_ratios(batch)
    q = taken(batch.q_values, batch.actions)
    horizon = delta.shape[1]

    def step(carry: tuple[jax.Array, jax.Array, jax.Array], k: jax.Array):
        state, discount, total = carry
        state_new, beta = update(state, _shift(rho, k), k)
        beta = jnp.where(k == 0, jnp.ones_like(beta), beta)
        state = jnp.where(k == 0, state, state_new)
        total = total + discount * beta * _shift(delta, k)
        discount = discount * _shift(batch.discounts, k)
        return (state, discount, total), None

    carry = (init_state, jnp.ones_like(delta), jnp.zeros_like(delta))
    (_, _, total), _ = jax.lax.scan(step, carry, jnp.arange(horizon))
    return q + total


def peng_returns(batch: Batch, lam: float) -> jax.Array:
    """Peng's Q(λ): G_i = r_i + γ_i [(1 − λ) V_{i+1} + λ G_{i+1}], G_T = V_T."""
    v = bootstrap_values(batch)
    lam = jnp.asarray(lam, v.dtype)

    def step(carry: jax.Array, inputs: tuple[jax.Array, jax.Array, jax.Array]) -> tuple[jax.Array, jax.Array]:
        r, g, v_next = inputs
        out = r + g * ((1 - lam) * v_next + lam * carry)
        return out, out

    _, out = jax.lax.scan(step, v[:, -1], (batch.rewards.T, batch.discounts.T, v[:, 1:].T), reverse=True)
    return out.T


def n_step_returns(batch: Batch, n: int) -> jax.Array:
    """Uncorrected n-step returns, bootstrapping from V at index min(i + n, T)."""
    v = bootstrap_values(batch)
    horizon = batch.rewards.shape[1]
    index = jnp.arange(horizon)[None, :]

    def step(carry: tuple[jax.Array, jax.Array], k: jax.Array):
        discount, total = carry
        valid = index + k < horizon
        total = total + jnp.where(valid, discount * _shift(batch.rewards, k), 0)
        discount = jnp.where(valid, discount * _shift(batch.discounts, k), discount)
        return (discount, total), None

    ones = jnp.ones_like(batch.rewards)
    (discount, total), _ = jax.lax.scan(step, (ones, jnp.zeros_like(ones)), jnp.arange(n))
    end = jnp.minimum(index + n, horizon)
    tail = jnp.take_along_axis(v, jnp.broadcast_to(end, batch.rewards.shape), axis=1)
    return total + discount * tail
