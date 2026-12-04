"""Shared inputs for the Harbor entry point and its registered checks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic_ai import Agent
    from verifier.application.artifacts import Delivery
    from verifier.application.controller import Room
    from verifier.judging.pilot import Plan
    from verifier.judging.visual import VisualDecision


@dataclass(frozen=True)
class NativeScenario:
    """The published criterion, deliveries, and independent clients for one check."""

    check: str
    requirement: str
    room: Room
    pilot: Agent[None, Plan]
    judge: Agent[None, VisualDecision]
    delivery: Delivery


@dataclass(frozen=True)
class VerificationContext:
    """The inspected project and private evidence directory for this invocation."""

    project: Path
    output: Path
    scenario: NativeScenario | None = None

    @property
    def live(self) -> NativeScenario:
        """Return the native scenario assigned by the supervisor.

        Raises:
            RuntimeError: A gameplay check was called before a room was allocated.
        """
        if self.scenario is None:
            raise RuntimeError(
                "The verifier has not allocated a native room for this check"
            )
        return self.scenario
