"""credit_lab: environments, learners, and reference return operators.

Importing the package turns on JAX's 64-bit mode, because the tabular part
works in float64. The deep part creates every array with an explicit 32-bit
dtype, so it is unaffected.
"""

import jax

jax.config.update("jax_enable_x64", True)

from credit_lab.types import AuxState, Batch, EnvSpec, Operator  # noqa: E402

__all__ = ["AuxState", "Batch", "EnvSpec", "Operator"]
