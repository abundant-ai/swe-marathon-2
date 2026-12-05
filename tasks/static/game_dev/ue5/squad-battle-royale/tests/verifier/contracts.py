"""Typed records shared by the verifier's entry point, checks and scoring."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Status = Literal["passed", "failed", "skipped"]


class EvaluationError(RuntimeError):
    """The evaluation itself could not be completed.

    Raised for infrastructure, budget and judge failures and for incomplete
    evidence. The entry point turns it into a non-zero exit with no reward file,
    so a broken evaluation is never recorded as a score.
    """


@dataclass(frozen=True)
class VerificationContext:
    """Where one evaluation reads its inputs and writes its outputs.

    Attributes:
        project: The submitted project folder holding `UEGame.uproject`.
        private: Trusted verifier inputs: sessions, rubric and judge references.
        out: Verifier-owned output directory for the reward and evidence.
        engine: Root of the Unreal Engine installation.
        wall_budget_s: Seconds this evaluation may spend before it must stop
            and raise `EvaluationError`.
    """

    project: Path
    private: Path
    out: Path
    engine: Path
    wall_budget_s: float


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one rubric criterion.

    Attributes:
        requirement: Criterion identifier from the rubric.
        status: `passed` when the criterion earned its full score, `failed`
            when it was assessed and earned less, `skipped` when a failed
            prerequisite meant it could not be assessed (it then scores 0).
        explanation: One or two sentences a reviewer can act on.
        measurements: Numbers behind the outcome. `score` is the criterion's
            score between 0 and 1 and is always present.
        evidence: Paths, relative to the attempt's evidence directory, of the
            logs and frames this outcome cites.
    """

    requirement: str
    status: Status
    explanation: str
    measurements: Mapping[str, float]
    evidence: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class VerificationResult:
    """Everything one evaluation concluded.

    Attributes:
        passed: True only when every criterion earned its full score.
        checks: One result per rubric criterion, in rubric order.
        metrics: Aggregates, including `reward` and one entry per dimension.
    """

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]
