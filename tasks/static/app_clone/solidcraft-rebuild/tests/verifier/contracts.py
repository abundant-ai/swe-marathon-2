"""Typed verifier contracts for solidcraft-rebuild."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

CheckStatus = Literal["passed", "failed", "skipped"]


class EvaluationError(Exception):
    """Infrastructure or grader failure; writes no reward and exits non-zero."""


@dataclass
class VerificationContext:
    app: Path
    data: Path
    gold: Path
    here: Path
    output: Path
    run: Path
    uid: int
    workers: int
    build_timeout: int
    grade_timeout: int
    cua_timeout: int
    report: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    requirement: str
    status: CheckStatus
    explanation: str
    metrics: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: dict[str, float]
