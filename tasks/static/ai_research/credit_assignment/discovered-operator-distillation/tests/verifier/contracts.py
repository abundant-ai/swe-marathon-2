"""Verifier records and settings. Submitted code never imports this module."""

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
        metrics: Numeric measurements; the component value is under ``score``.
        details: Per-case records for ``details.json``.
    """

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    metrics: Mapping[str, float] = field(default_factory=dict)
    details: Any = None


@dataclass(frozen=True)
class VerificationResult:
    """A completed evaluation: whether the gate held, every check, and the component values and reward."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class Limits:
    """Resource limits on the submitted rules.

    Attributes:
        rule_seconds: Published limit for one call on 16 episodes of 1,000 steps.
        benchmark_slack: Multiplier on ``rule_seconds`` for the CPU time measured on that benchmark.
        slack: Multiplier on ``rule_seconds`` for the wall-clock limit of calls during runs.
        min_call_seconds: Floor on the wall-clock limit of any call.
        load_seconds: Limit on importing the package and calling the factories.
        rss_bytes: Published peak resident-memory limit of the rule process.
        address_bytes: Address-space cap of the rule process (a safety net above ``rss_bytes``).
        package_bytes: Published cap on the size of ``rule_discovery``.
        workers: Parallel processes for learner runs.
        max_failed_runs: After this many failed learned-rule runs, the remaining ones are not attempted.
    """

    rule_seconds: float
    benchmark_slack: float
    slack: float
    min_call_seconds: float
    load_seconds: float
    rss_bytes: int
    address_bytes: int
    package_bytes: int
    workers: int
    max_failed_runs: int


@dataclass(frozen=True)
class ScoringConfig:
    """Reward weights and thresholds (author-only).

    Attributes:
        weights: Component weights: learned, fidelity, safe, safety, control, theory, report.
        tau: Error floor of the performance terms.
        parity_factor: Parity holds when E <= parity_factor * E_best + tau.
        heldout_share: Share of the held-out cells in L and D.
        safety_eval_share: Share of evaluation mode in S.
        adversarial_penalty: Multiplier on a mode's S when search finds an in-claim violation.
        residual_tolerance: Relative fixed-point tolerance of in-claim instances.
        modulus_cap: Largest modulus accepted as a contraction.
        modulus_slack: Absolute slack on measured moduli.
        random_pairs: Random (Q, Q') pairs per safety instance.
        adversarial_instances: In-claim instances per mode given to the adversarial search.
        adversarial_steps: Operator evaluations per adversarial instance.
        control_min_gap: Relative gap (J* - J_B) / |J*| below which a control cell counts parity only.
        probes_per_cell: Learned-rule batches kept per held-out cell for fidelity.
        rule_probe_instances: Safety instances on which the learned and faithful rules are also measured.
    """

    weights: Mapping[str, float]
    tau: float
    parity_factor: float
    heldout_share: float
    safety_eval_share: float
    adversarial_penalty: float
    residual_tolerance: float
    modulus_cap: float
    modulus_slack: float
    random_pairs: int
    adversarial_instances: int
    adversarial_steps: int
    control_min_gap: float
    probes_per_cell: int
    rule_probe_instances: int


@dataclass(frozen=True)
class JudgeSettings:
    """LLM judge request settings. The model name comes from the environment, never from files.

    Attributes:
        model_env: Environment variable holding the Pydantic AI model string.
        request_timeout_sec: Timeout of one provider request.
        request_retries: Provider-level retries.
        repair_retries: Times an answer that breaks a validation rule is returned for repair.
        max_output_tokens: Output token cap per request.
    """

    model_env: str
    request_timeout_sec: float
    request_retries: int
    repair_retries: int
    max_output_tokens: int


@dataclass
class VerificationContext:
    """Trusted paths, inputs, settings and shared state of one evaluation.

    Attributes:
        app: Submitted workspace containing ``rule_discovery/``.
        library: Directory containing the trusted ``rulelab`` package.
        worker: Sandbox worker script, readable by the sandbox users.
        rule_python: Interpreter for the rule process (the solver image's environment).
        output: Result directory.
        scratch: Root of per-worker scratch directories.
        sandbox_users: Users the rule processes run as, one per parallel worker; empty runs as the current user.
        limits, scoring, judge: Settings.
        cases: Private case definitions (``private/cases.json``).
        references: Calibrated reference results by cell id (``private/references.json``).
        salt: Per-version salt for probe and search seeds.
        quick: Reduced subset for local checks.
        judges_enabled: False skips the judges (local checks only).
        judge_model: Pydantic AI model override for development checks.
        completed: Results of checks already run.
        shared: Values computed by one check and read by later ones (rules, run results).
    """

    app: Path
    library: Path
    worker: Path
    rule_python: Path
    output: Path
    scratch: Path
    sandbox_users: tuple[str, ...]
    limits: Limits
    scoring: ScoringConfig
    judge: JudgeSettings
    cases: dict[str, Any]
    references: dict[str, Any]
    salt: int
    quick: bool = False
    judges_enabled: bool = True
    judge_model: Any = None
    completed: dict[str, CheckResult] = field(default_factory=dict)
    shared: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RegisteredCheck:
    """A requirement check, the checks it depends on, and whether the gate needs it."""

    name: str
    run: Callable[[VerificationContext], CheckResult]
    prerequisites: tuple[str, ...] = ()
    mandatory: bool = False
