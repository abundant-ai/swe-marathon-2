"""Verifier records. Submitted code never imports this module."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class CandidateFailure(Exception):
    """The submission did not meet a declared requirement."""


class EvaluationError(Exception):
    """Evaluation could not finish; no valid reward may be published."""


@dataclass(frozen=True)
class CheckResult:
    """One requirement's outcome and its measurements.

    Attributes:
        requirement: Registered check name.
        status: ``passed``, ``failed``, or ``skipped`` (a prerequisite failed).
        explanation: Short human-readable reason.
        metrics: Numeric measurements; the component score is under ``score``.
        details: Per-case records for ``details.json``.
    """

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    details: Any = None


@dataclass(frozen=True)
class VerificationResult:
    """A completed evaluation: the gate, every check, and the reward components."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class Limits:
    """Resource limits.

    Attributes:
        export_seconds: Time limit of one export request in the sandbox, after
            the first, which also imports the package.
        import_seconds: Time limit of the first export request.
        sandbox_memory_bytes: Address-space limit of the sandbox worker.
        unit_test_seconds: Time limit of the submitted unit tests.
        benchmark_seconds: Published limit for ``targets`` and ``observe`` on the
            tabular benchmark batch (32 × 1000, A = 8), one core, after compilation.
        reference_workload_seconds: Time of the trusted speed workload on the
            authoring machine; limits scale by how much slower this machine is.
        aux_bytes_per_seed: Published limit on the deep auxiliary state.
        deep_time_ratio: Published limit on deep wall time relative to Retrace.
        deep_time_slack: Multiplier on ``deep_time_ratio`` for timing noise.
        job_seconds_tabular: Hard cap on one tabular case job.
        job_seconds_deep: Hard cap on one deep instance job.
        job_seconds_safety: Hard cap on one safety case job.
        workers: Parallel trusted jobs on CPU.
    """

    export_seconds: float
    import_seconds: float
    sandbox_memory_bytes: int
    unit_test_seconds: float
    benchmark_seconds: float
    reference_workload_seconds: float
    aux_bytes_per_seed: int
    deep_time_ratio: float
    deep_time_slack: float
    job_seconds_tabular: float
    job_seconds_deep: float
    job_seconds_safety: float
    workers: int


@dataclass(frozen=True)
class ScoringConfig:
    """Reward weights and thresholds (author-only, mirrored in the README)."""

    weights: Mapping[str, float]
    parity_share: float
    tabular_tolerance: float
    tabular_slack: float
    tabular_gain_c: float
    deep_gain_c: float
    deep_min_gap: float
    deep_final_fraction: float
    bootstrap_resamples: int
    theory_weights: Mapping[str, float]
    theory_values: Mapping[str, float]
    agreement_values: Mapping[str, float]
    contraction_margin: float
    fixed_point_tol64: float
    fixed_point_tol32: float
    contraction_tol32: float


@dataclass(frozen=True)
class JudgeSettings:
    """LLM judge request settings. The model name comes from the environment."""

    model_env: str
    request_timeout_sec: float
    request_retries: int
    repair_retries: int
    max_output_tokens: int


@dataclass
class VerificationContext:
    """Trusted paths, inputs, and limits for one evaluation.

    Attributes:
        app: Submitted workspace, containing ``trace_op/``.
        library: Directory containing the trusted ``credit_lab`` package.
        worker: Sandbox worker script.
        output: Result directory.
        scratch: Writable parent of the sandbox scratch directories.
        sandbox_users: Users the sandbox runs as; empty runs it as the current
            user (local development only).
        runtime_python: Interpreter of the solver image's Python environment.
        limits: Resource limits.
        scoring: Reward configuration.
        judge: Judge settings.
        cases: Private cases from ``private/cases.json``.
        references: Stored reference results from ``private/references.json``.
        salt: Per-version salt for fresh safety cases and bootstrap resampling.
        judges_enabled: ``False`` skips the judges (local runs only).
        judge_model: Pydantic AI model override for author checks.
        completed: Results of checks already run, by name.
        operator: Exported operator bundles, filled by the contract check.
    """

    app: Path
    library: Path
    worker: Path
    output: Path
    scratch: Path
    sandbox_users: tuple[str, ...]
    runtime_python: Path
    limits: Limits
    scoring: ScoringConfig
    judge: JudgeSettings
    cases: dict[str, Any]
    references: dict[str, Any]
    salt: int
    judges_enabled: bool = True
    judge_model: Any = None
    completed: dict[str, CheckResult] = field(default_factory=dict)
    operator: Any = None


@dataclass(frozen=True)
class RegisteredCheck:
    """A requirement check and the checks it depends on."""

    name: str
    run: Callable[[VerificationContext], CheckResult]
    prerequisites: tuple[str, ...] = ()
    mandatory: bool = False
