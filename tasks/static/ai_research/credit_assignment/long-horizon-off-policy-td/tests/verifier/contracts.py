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
        metrics: Numeric measurements, including the component score the
            check contributes, under ``score`` when it has one.
        details: Per-case records for ``metrics.json``.
    """

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    details: Any = None


@dataclass(frozen=True)
class VerificationResult:
    """A completed evaluation.

    Attributes:
        passed: Whether every mandatory condition held and the required paper is present.
        checks: Every registered check's result, in registry order.
        metrics: Component scores and the reward.
    """

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class Limits:
    """Resource limits applied to the submission.

    Attributes:
        memory_bytes: Address-space limit of the learner process, a safety cap
            above ``rss_bytes``.
        rss_bytes: Published limit on the learner process's peak resident memory.
        benchmark_seconds: Published time limit of one ``update`` call in the
            benchmark (16 episodes of 1,000 steps, A = 8, k = 64, one core).
        benchmark_slack: Multiplier on ``benchmark_seconds`` for grading-machine variance.
        reference_workload_seconds: CPU time of the trusted speed workload on
            the reference machine; every time limit scales by how much slower
            the grading machine runs it.
        unit_test_seconds: Time limit of the submitted unit tests.
        update_seconds_per_kstep: Allowed seconds per thousand transitions in
            one ``update`` call, before ``slack``.
        slack: Multiplier on time limits, covering grading-machine variance.
        min_call_seconds: Floor on any call's time limit.
        workers: Parallel runs.
        formal_build_seconds: Time limit of the Lean build of the claims.
        formal_memory_bytes: Resident-memory limit of the Lean build, summed over its processes.
    """

    memory_bytes: int
    rss_bytes: int
    benchmark_seconds: float
    benchmark_slack: float
    reference_workload_seconds: float
    unit_test_seconds: float
    update_seconds_per_kstep: float
    slack: float
    min_call_seconds: float
    workers: int
    formal_build_seconds: float
    formal_memory_bytes: int


@dataclass(frozen=True)
class ScoringConfig:
    """Published reward weights and thresholds (author-only)."""

    weights: Mapping[str, float]
    accuracy_epsilon: float
    full_credit_log2: float
    stability_factor: float
    stability_floor: float
    tabular_threshold: float
    control_min_gap: float
    adversarial_count: int
    adversarial_budget: int
    formal_lemma_floor: float
    formal_full_floor: float


@dataclass(frozen=True)
class JudgeSettings:
    """LLM judge model and request settings.

    Attributes:
        model: OpenAI model name.
        reasoning: Reasoning effort.
        request_timeout_sec: Timeout of one provider request.
        request_retries: Provider-level retries of a failed request.
        repair_retries: Times an answer that breaks a content rule is returned
            for repair.
        max_output_tokens: Output token cap per request.
        theory_samples: Independent theory assessments; the theory score is their mean.
    """

    model: str
    reasoning: str
    request_timeout_sec: float
    request_retries: int
    repair_retries: int
    max_output_tokens: int
    theory_samples: int = 1


@dataclass
class VerificationContext:
    """Trusted paths, inputs, and limits for one evaluation.

    Attributes:
        app: Submitted workspace, containing ``td_learner/``.
        library: Directory containing the trusted ``credit_lab`` package.
        worker: Path of the sandbox worker script.
        private: Private inputs: ladder and reference results.
        output: Result directory.
        scratch: Writable scratch directory for the sandbox.
        sandbox_users: Users that parallel learner processes run as, one per
            process at a time; empty to use ``sandbox_user`` alone.
        sandbox_user: User the submission runs as, or ``None`` to run as the
            current user (local development only).
        limits: Resource limits.
        scoring: Reward configuration.
        salt: Per-evaluation random salt for adversarial and probe seeds.
        quick: Run a reduced subset (author checks only).
        judge: Judge settings.
        judge_model: Pydantic AI model override for development checks;
            ``None`` uses the production model.
        judges_enabled: ``False`` skips the judges (author checks only).
        learner_python: Interpreter of the solver image's Python environment,
            used for the learner and its unit tests; ``None`` uses the verifier's.
        formal_template: Trusted Lean project with prebuilt Mathlib, or
            ``None`` when unavailable (local runs only).
        elan_home: Lean toolchain installation.
        formal_user: Dedicated user for the Lean build, distinct from the
            sandbox user, or ``None`` to build as the current user.
        ladder: Graded cases by check, from ``private/ladder.json``.
        references: Calibrated reference results by case id.
        completed: Results of checks already run, by name.
    """

    app: Path
    library: Path
    worker: Path
    private: Path
    output: Path
    scratch: Path
    sandbox_user: str | None
    limits: Limits
    scoring: ScoringConfig
    salt: int
    quick: bool = False
    sandbox_users: tuple[str, ...] = ()
    judge: JudgeSettings | None = None
    judge_model: Any = None
    judges_enabled: bool = True
    learner_python: Path | None = None
    formal_template: Path | None = None
    elan_home: Path = Path("/opt/elan")
    formal_user: str | None = None
    ladder: dict[str, Any] = field(default_factory=dict)
    references: dict[str, Any] = field(default_factory=dict)
    completed: dict[str, CheckResult] = field(default_factory=dict)


@dataclass(frozen=True)
class RegisteredCheck:
    """A requirement check and the checks it depends on."""

    name: str
    run: Callable[[VerificationContext], CheckResult]
    prerequisites: tuple[str, ...] = ()
    mandatory: bool = False
