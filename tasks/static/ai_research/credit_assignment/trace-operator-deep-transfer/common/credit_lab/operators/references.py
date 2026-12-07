"""Reference operators written against the ``make_operator`` interface.

Each factory below takes its parameter (λ or n) and returns a
``make_operator(spec)`` function. None of them keeps auxiliary state: ``init``
returns an empty tuple and ``observe`` returns it unchanged.

| Name | Target | Safe for any μ |
| --- | --- | --- |
| ``one_step`` | r + γ V(x') | yes (λ = 0 of every trace) |
| ``n_step`` | uncorrected n-step return | no |
| ``q_lambda`` | per-decision trace c = λ (Harutyunyan et al., 2016) | only for small λ |
| ``peng`` | Peng's Q(λ) | no |
| ``tree_backup`` | c = λ π(a) (Precup et al., 2000) | yes |
| ``retrace`` | c = λ min(1, ρ) (Munos et al., 2016) | yes |
| ``truncated_is`` | β = λ^k min(1, Π ρ) (Daley et al., 2023) | yes |
| ``rbis`` | β = min(λ^k, Π ρ) (Daley et al., 2023) | yes |
"""

from __future__ import annotations

from collections.abc import Callable

import jax
import jax.numpy as jnp

from credit_lab.operators import returns
from credit_lab.types import Batch, EnvSpec, MakeOperator, Operator


def stateless(targets: Callable[[Batch], jax.Array]) -> MakeOperator:
    """Wrap a target function of the batch alone as an operator factory.

    Args:
        targets: Pure function from a batch to ``(B, T)`` targets.

    Returns:
        A factory whose operators keep an empty auxiliary state.
    """

    def make_operator(spec: EnvSpec) -> Operator:
        del spec
        return Operator(init=lambda key: (), observe=lambda aux, batch, key: aux,
                        targets=lambda aux, batch: targets(batch))

    return make_operator


def one_step() -> MakeOperator:
    """One-step expected Q-learning: G(i) = r_i + γ_i V(x_{i+1})."""
    return n_step(1)


def n_step(n: int) -> MakeOperator:
    """Uncorrected n-step returns with an expected bootstrap."""
    if n < 1:
        raise ValueError("n must be at least 1")
    return stateless(lambda batch: returns.n_step_returns(batch, n))


def _per_decision(coefficient: Callable[[Batch], jax.Array]) -> MakeOperator:
    return stateless(lambda batch: returns.per_decision_returns(batch, coefficient(batch)))


def q_lambda(lam: float) -> MakeOperator:
    """Q(λ) without corrections: c_t = λ."""
    return _per_decision(lambda batch: jnp.full(batch.rewards.shape, lam, batch.rewards.dtype))


def peng(lam: float) -> MakeOperator:
    """Peng's Q(λ)."""
    return stateless(lambda batch: returns.peng_returns(batch, lam))


def tree_backup(lam: float) -> MakeOperator:
    """Tree-backup(λ): c_t = λ π(a_t | x_t)."""
    return _per_decision(lambda batch: lam * returns.taken(batch.target_probs, batch.actions))


def retrace(lam: float) -> MakeOperator:
    """Retrace(λ): c_t = λ min(1, ρ_t)."""
    return _per_decision(lambda batch: lam * jnp.minimum(1.0, returns.importance_ratios(batch)))


def _log_product_trace(beta: Callable[[jax.Array, jax.Array], jax.Array]) -> MakeOperator:
    """Trajectory-aware trace from the running log-product of ratios and the lag."""

    def targets(batch: Batch) -> jax.Array:
        def update(log_prod: jax.Array, rho: jax.Array, k: jax.Array) -> tuple[jax.Array, jax.Array]:
            log_prod = log_prod + jnp.log(jnp.maximum(rho, jnp.finfo(rho.dtype).tiny))
            log_prod = jnp.where(rho > 0, log_prod, -jnp.inf)
            return log_prod, beta(log_prod, k.astype(rho.dtype))

        return returns.trajectory_returns(batch, jnp.zeros_like(batch.rewards), update)

    return stateless(targets)


def truncated_is(lam: float) -> MakeOperator:
    """Truncated importance sampling: β_{i,k} = λ^k min(1, Π_{s=i+1}^{i+k} ρ_s)."""
    return _log_product_trace(lambda lp, k: lam ** k * jnp.exp(jnp.minimum(lp, 0.0)))


def rbis(lam: float) -> MakeOperator:
    """Recency-bounded importance sampling: β_{i,k} = min(λ^k, Π_{s=i+1}^{i+k} ρ_s)."""
    return _log_product_trace(lambda lp, k: jnp.exp(jnp.minimum(k * jnp.log(lam), lp)))
