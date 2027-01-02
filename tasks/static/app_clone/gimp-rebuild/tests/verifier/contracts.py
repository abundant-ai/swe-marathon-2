"""Shared contracts and data types for the gimp-rebuild verifier."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


class EvaluationError(Exception):
    """Raised on grader or infrastructure failure; voids reward and exits non-zero."""


@dataclass(frozen=True)
class CheckResult:
    """Outcome and metrics for one registered verification stage."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Aggregated verifier result across all checks."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass
class VerificationContext:
    """Runtime paths, UIDs, budgets, and shared diagnostic report."""

    app: Path  # /app/rebuild
    data: Path  # /data (root-only fixtures & cases)
    gold: Path  # /opt/gimp-gold (root-only reference GIMP 3.0.8)
    here: Path  # /tests
    output: Path  # /logs/verifier
    run: Path  # /run/verifier (root-only scratch)
    uid: int  # 10001 (build & CUA submission user)
    worker_uids: tuple[
        int, ...
    ]  # isolated worker UIDs (10100..10115) for parallel CLI runs
    workers: int
    build_timeout: float
    grade_timeout: float
    cua_timeout: float
    per_run_timeout: float = 120.0
    per_run_rss_bytes: int = 2 * (
        1 << 30
    )  # 2 GiB physical RSS limit per submission invocation
    report: dict = field(default_factory=dict)
