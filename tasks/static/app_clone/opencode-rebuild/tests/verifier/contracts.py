"""Shared data contracts for the opencode-rebuild verifier.

Defines the typed context, check result, verification result, and grader error
types required by the SWE-Marathon v2 verifier contract.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


class EvaluationError(Exception):
    """Raised when verifier infrastructure fails so no invalid reward is written."""


@dataclass(frozen=True)
class CheckResult:
    """Outcome and metrics for one registered verification check."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Aggregated result returned by verify() across all registered checks."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass
class VerificationContext:
    """Trusted paths, resource limits, and report accumulator passed to checks.

    Attributes:
        app: Candidate submission root (/app/rebuild); compile.sh builds bin/opencode.
        data: Root-only private test case manifest and fixture directory (/data).
        gold: Root-only stock OpenCode 2.6.6 installation directory (/opt/gold).
        here: Root-only verifier source tree (/tests).
        output: Root-only verifier output directory (/logs/verifier).
        run: Root-only scratch directory for gold outputs (/run/verifier).
        uid: Primary unprivileged numeric UID (10001) used to build and execute submissions.
        workers: Maximum concurrent worker count for deterministic grading.
        build_timeout: Maximum seconds allowed for compile.sh.
        grade_timeout: Maximum total seconds allowed for deterministic case grading.
        cua_timeout: Maximum seconds allowed for the side-by-side CUA rubric stage.
        report: Mutable diagnostic dictionary persisted to report.json by verify.py.
    """

    app: Path
    data: Path
    gold: Path
    here: Path
    output: Path
    run: Path
    uid: int
    workers: int
    build_timeout: float
    grade_timeout: float
    cua_timeout: float
    report: dict = field(default_factory=dict)
