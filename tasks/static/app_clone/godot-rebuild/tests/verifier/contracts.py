"""Types shared by the Godot verifier modules."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


class EvaluationError(Exception):
    """The grader itself failed: no reward is written and the trial errors."""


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
    app: Path             # submission (/app/rebuild); compile.sh builds bin/godot
    data: Path            # cases/, gdsuite/, excluded.json (root-only)
    gold: Path            # stock Godot 4.8-stable (root-only)
    here: Path            # /tests: verifier/ and cua/
    output: Path          # /logs/verifier: report, raw_scores, reward
    run: Path             # root-only scratch for gold outputs
    uid: int              # unprivileged user (10001) that builds and runs submission
    workers: int
    build_timeout: float
    grade_timeout: float
    cua_timeout: float
    overall_deadline: float | None = None
    report: dict = field(default_factory=dict)
