"""The budgeted importance-sampling trace rule, one start index at a time.

For a target started at index i, the trace coefficient of the TD error k steps
later is

    β_0 = 1,    β_k = min(B, λ ρ_{i+k} β_{k-1}),

where ρ_t = π(a_t | x_t) / μ(a_t | x_t). Because β_k ≤ ρ_{i+k} β_{k-1}, the
expected operator is a sup-norm contraction with modulus at most γ for every
behavior policy with full support where π has it, and Q^π is its fixed point.
The budget B > 1 lets a run of likely actions (ρ > 1) build up credit that
later unlikely actions (ρ < 1) spend, instead of cutting at each of them as
Retrace does. λ ≤ 1 bounds how far the budget can carry.

The cap keeps every coefficient at most B, so the rule cannot overflow; a
coefficient that underflows to 0 only cuts a trace that was already negligible.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp


def next_coefficient(beta: jax.Array, rho: jax.Array, lam: float, budget: float) -> jax.Array:
    """β_k from β_{k-1} and ρ_{i+k}.

    Args:
        beta: β_{k-1}, in [0, budget].
        rho: The importance ratio at the new step; 0 for an action π never takes.
        lam: λ in [0, 1].
        budget: B ≥ 1.

    Returns:
        β_k = min(B, λ ρ β_{k-1}).
    """
    return jnp.minimum(budget, lam * rho * beta)
