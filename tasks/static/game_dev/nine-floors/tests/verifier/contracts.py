"""Private scoring dimensions and durable result types."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .test_accuracy import Shot

WEIGHTS = {
    "world": 0.10,
    "economy": 0.15,
    "survival": 0.10,
    "combat": 0.16,
    "magic": 0.10,
    "campaign": 0.12,
    "journeys": 0.12,
    "compiled": 0.05,
    "gameplay": 0.10,
}


@dataclass(frozen=True)
class VerificationContext:
    """Fresh verifier-owned directory for named frames, decisions and diagnostics."""

    output: Path
    seed: int = 34127
    requirement: str = ""
    observations: dict[str, dict[str, list[bool]]] = field(default_factory=dict)
    samples: list["Shot"] = field(default_factory=list)
    scenes: dict[str, float] = field(default_factory=dict)
    unavailable: str = ""


@dataclass(frozen=True)
class CheckResult:
    """A normalized dimension score with named observations or a failure reason."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    score: float


@dataclass(frozen=True)
class VerificationResult:
    """The fixed-denominator reward and all contributing observations."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]
