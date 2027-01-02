"""Shared data contracts for the qgis-rebuild verifier."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class EvaluationError(Exception):
    """Raised when the verifier itself encounters an infrastructure or contract failure."""


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single top-level verifier stage."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Complete evaluation outcome across all verifier stages."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class CaseSpec:
    """One deterministic test case loaded from the private dataset manifest."""

    case_id: str
    family: str
    kind: str
    argv: tuple[str, ...]
    input_dir: str
    expected_dir: str
    expected_exit: int
    timeout_sec: float
    checks: tuple[dict[str, Any], ...]
    env: Mapping[str, str] = field(default_factory=dict)
    description: str = ""
    requires_cases: tuple[str, ...] = ()
    stdin_text: str | None = None
    allowed_exits: tuple[int, ...] = ()
    needs_display: bool = False


@dataclass
class VerificationContext:
    """Runtime paths, limits, worker pool, and accumulated outcomes for one grading run."""

    app: Path
    dataset: Path
    gold_bin: Path
    cases: tuple[CaseSpec, ...]
    output: Path
    work: Path
    uid: int
    gid: int
    workers: int
    worker_uids: tuple[tuple[int, int], ...]
    build_timeout: float
    per_run_rss_bytes: int
    aggregate_rss_bytes: int
    deadline: float = float("inf")
    run_cua: bool = True
    case_outcomes: dict[str, dict[str, Any]] = field(default_factory=dict)
    family_scores: dict[str, dict[str, Any]] = field(default_factory=dict)
    cua_score: float | None = None
