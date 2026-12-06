"""Fixed hyper-parameters for the learner.

The configuration may depend on the *sizes*, the discount ``gamma`` and the
``mode`` in the :class:`~credit_lab.types.EnvSpec`.  It must not depend on the
spec's ``seed``, on the environment family, or on any file, environment
variable, or shared state.  The rule below is the single rule used everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from credit_lab.types import EnvSpec

# --- Tuned constants (one rule, applied to every instance) -------------------

# Dense accumulation is used up to this feature dimension; above it the trace
# and the normal-equation matrix are kept sparse.  Dense BLAS matmuls are much
# faster for small d and are required to meet the tight update-time limit on
# the reference workload (d = 512, k = 64).
DENSE_MAX_DIM = 4096
# Sparse accumulation is used up to this feature dimension.
SPARSE_MAX_DIM = 20000
# Number of feature slots kept in the (pruned) eligibility trace.  Bounds the
# per-step work when d is large.
MAX_TRACE_SLOTS = 4096
# Trace entries below this fraction of the largest entry are dropped.
TRACE_PRUNE = 1.0e-4

# Step sizes / rates as a function of the discount.  The effective planning
# horizon of a trace is ~ 1 / (1 - gamma * lam); we keep it long by tying lam to
# gamma.
def _lam(gamma: float) -> float:
    # lam in [LAM_LO, LAM_HI]; long enough to bridge delayed rewards but short
    # enough that the (bounded) trace is cheap.
    base = 0.98 - 0.5 * (1.0 - gamma) * 10.0
    return float(min(0.99, max(0.90, base)))


@dataclass(frozen=True)
class LearnerConfig:
    """The complete set of settings the learner uses.

    Attributes:
        lam: Trace parameter lambda in [0, 1).
        retrace: Use Retrace coefficients ``lam * min(1, rho)`` when True,
            otherwise ``lam * rho``.
        ridge: Ridge coefficient relative to the mean diagonal of the
            accumulated normal-equation matrix.
        sync: Batches between refreshes of the target weights used to compute
            the bootstrap targets and importance ratios.
        dense_max_dim: Accumulate densely when ``feature_dim <= dense_max_dim``.
        sparse_max_dim: Accumulate sparsely when ``feature_dim <= sparse_max_dim``.
        max_trace_slots: Cap on the number of slots in the eligibility trace.
        trace_prune: Relative magnitude below which trace slots are dropped.
        cg_iters: CG iterations per ``update`` in the large-dimension path.
        cg_tol: Relative residual tolerance for the CG solve.
        alpha_decay: Multiplicative shrink of the trace per step, on top of the
            discount and correction, giving an effective-horizon cap.
    """

    lam: float = 0.95
    retrace: bool = True
    ridge: float = 1.0e-10
    sync: int = 1
    dense_max_dim: int = DENSE_MAX_DIM
    sparse_max_dim: int = SPARSE_MAX_DIM
    max_trace_slots: int = MAX_TRACE_SLOTS
    trace_prune: float = TRACE_PRUNE
    cg_iters: int = 40
    cg_tol: float = 1.0e-10
    factor_max_dim: int = 512
    semi_gradient_alpha: float = 0.0


def config_for(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> LearnerConfig:
    """Return the learner configuration for ``spec`` in ``mode``.

    Depends only on ``spec.feature_dim``, ``spec.max_active``, ``spec.gamma``,
    ``spec.num_actions`` and ``mode`` -- never on ``spec.seed``.
    """
    lam = _lam(spec.gamma)
    # More active features per pair -> shorter trace support cap is needed to
    # keep the per-step work bounded; we still keep the same rule for the tests.
    slots = min(MAX_TRACE_SLOTS, max(512, 8192 // max(spec.max_active, 1)))
    ridge = 1.0e-10
    if mode == "control":
        ridge = 3.0e-10
    return LearnerConfig(lam=lam, ridge=ridge, max_trace_slots=slots)
