"""Types shared by the verifier modules."""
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
    app: Path             # the submission (/app/rebuild); compile.sh builds bin/gmsh, lib/libgmsh.so.4.15
    data: Path            # cases/, tree/, api/gmsh.py (root-only)
    gold: Path            # the real Gmsh 4.15.2 (root-only)
    here: Path            # /tests: verifier/ and cua/
    output: Path          # /logs/verifier: report and reward
    run: Path             # root-only scratch for the gold's outputs
    uid: int              # unprivileged user that builds and runs the submission
    workers: int
    build_timeout: float
    grade_timeout: float
    cua_timeout: float
    report: dict = field(default_factory=dict)   # details written to report.json
