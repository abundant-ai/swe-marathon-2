"""The ``make_operator`` factory: budgeted importance-sampling traces.

The auxiliary state counts the batches observed. The rule does not use it;
it is kept so the interface's state path is exercised and visible in tests.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp
from credit_lab.types import Batch, EnvSpec, Operator

from trace_op import compute, rule
from trace_op.config import BUDGET, LAMBDA


def make_operator(spec: EnvSpec) -> Operator:
    """Create the operator for one environment instance.

    The rule and its configuration are the same for every instance; ``spec``
    is not consulted beyond the interface.
    """
    del spec

    def init(key: jax.Array) -> dict[str, jax.Array]:
        del key
        return {"batches": jnp.zeros((), jnp.int32)}

    def observe(aux: dict[str, jax.Array], batch: Batch, key: jax.Array) -> dict[str, jax.Array]:
        del batch, key
        return {"batches": aux["batches"] + 1}

    def targets(aux: dict[str, jax.Array], batch: Batch) -> jax.Array:
        del aux
        return compute.trace_targets(batch, lambda beta, rho: rule.next_coefficient(beta, rho, LAMBDA, BUDGET))

    return Operator(init=init, observe=observe, targets=targets)
