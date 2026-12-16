"""Evidence gathered once and shared by every check."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from verifier.contracts import (
    Description,
    GameOutcome,
    GamePlan,
    Preset,
    VerificationContext,
)


@dataclass(frozen=True)
class Evidence:
    """Observations of the submission collected by the verifier's stages.

    Attributes:
        context: The verification context.
        plans: Every planned game.
        package: Problems with the delivered files.
        preset: The preset as the trusted process read it.
        build_failures: Reason per game whose programs were not built or loaded.
        descriptions: What the loader read from each built game's programs.
        outcomes: One outcome per planned game, in plan order.
        isolation: The users the sandbox and the run processes ran as.
    """

    context: VerificationContext
    plans: tuple[GamePlan, ...]
    package: tuple[str, ...]
    preset: Preset
    build_failures: Mapping[str, str]
    descriptions: Mapping[str, Description]
    outcomes: tuple[GameOutcome, ...]
    isolation: Mapping[str, str]
