"""Evidence gathered once and shared by every check."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from verifier.contracts import RunOutcome, RunPlan, VerificationContext


@dataclass(frozen=True)
class Evidence:
    """Observations of the submission collected by the verifier's stages.

    Attributes:
        context: The verification context.
        plans: Every planned run.
        build_failures: Reason per run index whose learner failed to build.
        outcomes: One outcome per planned run, in plan order.
    """

    context: VerificationContext
    plans: tuple[RunPlan, ...]
    build_failures: Mapping[int, str]
    outcomes: tuple[RunOutcome, ...]
