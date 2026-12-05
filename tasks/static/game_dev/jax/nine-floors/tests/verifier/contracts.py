"""Result types and fixed settings shared by the verifier's modules."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

FAMILIES = (
    "world",
    "economy",
    "survival",
    "combat",
    "magic",
    "campaign",
    "journeys",
    "chance",
    "interface",
)


@dataclass(frozen=True)
class Settings:
    """Tolerances, time allowances and the reward threshold."""

    channel_tolerance: int = 2
    reward_tolerance: float = 1e-4
    floor: float = 0.9
    start_seconds: float = 300.0
    session_seconds: float = 60.0
    call_seconds: float = 0.25
    restarts: int = 12
    evidence_frames: int = 40


@dataclass(frozen=True)
class Outcome:
    """What happened to one private session."""

    family: str
    name: str
    passed: bool
    reason: str = ""
    call: int = -1
    evidence: str = ""


@dataclass(frozen=True)
class VerificationContext:
    """Paths of one evaluation, and the outcomes once the sessions have run."""

    game: Path
    recorded: Path
    runner: Path
    output: Path
    settings: Settings = Settings()
    requirement: str = ""
    outcomes: tuple[Outcome, ...] = ()


@dataclass(frozen=True)
class CheckResult:
    """The share of one family's sessions that matched."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    score: float


@dataclass(frozen=True)
class VerificationResult:
    """Per-family results and the published reward."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


class EvaluationError(Exception):
    """The evaluation itself failed, so no reward is valid."""
