"""Verifier records and errors. Submitted code never imports this module."""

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
    """One requirement's outcome.

    Attributes:
        requirement: Registered check name.
        status: ``passed``, ``failed``, or ``skipped``.
        explanation: Short reason.
        metrics: Measurements, with the component's value in [0, 1] under ``score``.
        details: Per-case records for ``details.json``.
    """

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    details: Any = None


@dataclass(frozen=True)
class VerificationResult:
    """A completed evaluation: every check in registry order, the components, and the reward."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class Limits:
    """Resource limits on the submitted learner.

    Attributes:
        rss_bytes: Peak resident memory of a learner's processes; reaching it fails the run.
        address_bytes: Address-space limit the worker sets on itself, a safety cap above ``rss_bytes``.
        steps_per_second: Required ``update`` throughput on one core.
        slack: Multiplier on every time limit for grading-machine variance.
        grace_seconds: Extra ``update`` time per run on top of the throughput allowance.
        benchmark_seconds: Time limit of the benchmark ``update`` batch.
        credit_seconds: Time limit of ``credit`` on a 1,000-step episode.
        query_seconds_per_row: Allowance per queried row in measurement calls.
        min_call_seconds: Floor of any call's wall-clock limit.
        unit_test_seconds: Time limit of the submitted unit tests.
        workers: Parallel learner runs.
    """

    rss_bytes: int
    address_bytes: int
    steps_per_second: float
    slack: float
    grace_seconds: float
    benchmark_seconds: float
    credit_seconds: float
    query_seconds_per_row: float
    min_call_seconds: float
    unit_test_seconds: float
    workers: int


@dataclass(frozen=True)
class Scoring:
    """Reward weights and the constants of the per-case terms.

    Attributes:
        weights: Component name to weight; they sum to 1.
        tau: Floor τ on errors in the improvement term.
        parity_factor: Parity holds when E ≤ parity_factor · E_B + τ.
        doubling_scale: c in u / (u + c), u = log₂(E_B / max(E, τ)).
        error_cap: Errors above this count as this in curve areas.
        consistency_value: Value-error threshold of a consistency case.
        consistency_credit: Credit-error threshold of a consistency case.
        stability_factor: A stability case passes at most this times the best reference, plus τ.
        bound_factor: A stability case fails if a value estimate exceeds this times max |V^π|.
        control_min_gap: Control cases with G* − G_B below this fraction of |G*| score parity only.
    """

    weights: Mapping[str, float]
    tau: float
    parity_factor: float
    doubling_scale: float
    error_cap: float
    consistency_value: float
    consistency_credit: float
    stability_factor: float
    bound_factor: float
    control_min_gap: float


@dataclass(frozen=True)
class JudgeSettings:
    """LLM judge settings; the model name comes from the ``JUDGE_MODEL`` environment variable."""

    request_timeout_sec: float
    request_retries: int
    max_output_tokens: int
    theory_samples: int


@dataclass
class VerificationContext:
    """Everything a check needs.

    Attributes:
        app: The submitted workspace.
        library: Directory with the trusted ``coop_lab`` and the worker.
        worker: Path of ``worker.py``, readable by the sandbox users.
        private: Directory of the private cases and reference results.
        output: Where reports go.
        scratch: Root of per-run working directories (mode 0711).
        sandbox_users: Accounts for learner processes; empty runs them as the current user.
        learner_python: Interpreter for learner processes and unit tests.
        limits: Resource limits.
        scoring: Reward constants.
        judge: Judge settings.
        judges_enabled: False only for local runs.
        cases: The private case set.
        references: Precomputed reference results by case id.
        completed: Results of checks run so far.
        shared: Values checks hand to later checks, such as the staged code and accuracy runs.
    """

    app: Path
    library: Path
    worker: Path
    private: Path
    output: Path
    scratch: Path
    sandbox_users: tuple[str, ...]
    learner_python: Path
    limits: Limits
    scoring: Scoring
    judge: JudgeSettings
    judges_enabled: bool
    cases: Any
    references: Mapping[str, Any]
    completed: dict[str, CheckResult] = field(default_factory=dict)
    shared: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RegisteredCheck:
    """A check, the checks that must pass before it runs, and whether it gates the reward."""

    name: str
    run: Callable[[VerificationContext], CheckResult]
    prerequisites: tuple[str, ...] = ()
    mandatory: bool = False
