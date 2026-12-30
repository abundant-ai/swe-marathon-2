"""Shared verification types for blender-rebuild."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


class EvaluationError(Exception):
    """Raised when the grading harness itself fails; no reward file is written."""


@dataclass(frozen=True)
class CheckResult:
    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass
class VerificationContext:
    app: Path             # /app/rebuild; compile.sh builds /app/rebuild/bin/blender
    data: Path            # /data: cases/, testdata/, upstream_tests/ (root-only)
    gold: Path            # /opt/gold: real Blender 4.3.2 (root-only)
    here: Path            # /tests: verifier/ and cua/
    output: Path          # /logs/verifier: report, raw_scores, reward
    run: Path             # /run/verifier: root-only scratch for gold outputs
    uid: int              # unprivileged uid (10001) for building and running submission
    workers: int
    build_timeout: float
    grade_timeout: float
    cua_timeout: float
    report: dict = field(default_factory=dict)
