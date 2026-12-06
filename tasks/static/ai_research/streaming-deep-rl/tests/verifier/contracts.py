"""Typed records passed between the verifier's stages."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class EvaluationError(RuntimeError):
    """The evaluation could not be carried out; no reward may be reported."""


@dataclass(frozen=True)
class TaskPlan:
    """One evaluation task and the reference points its scores are compared with.

    Attributes:
        name: Task name in the public pool.
        family: ``"continuous"`` or ``"discrete"``.
        steps: Environment steps per run.
        floor: Mean score of the reference learner on this task.
        ceiling: Score that counts as the whole gap closed.
        random: Mean score of a uniformly random policy, kept for reference.
        scored: Whether the task's runs count towards performance. Unscored
            tasks are run briefly to check that the learner works on them.
    """

    name: str
    family: Literal["continuous", "discrete"]
    steps: int
    floor: float
    ceiling: float
    random: float
    scored: bool = True


@dataclass(frozen=True)
class Config:
    """Private evaluation settings loaded from ``private/eval.json``."""

    tasks: tuple[TaskPlan, ...]
    development: tuple[str, ...]
    full_steps: int
    seeds_per_task: int
    permute: bool
    max_extra: int
    scale_decades: float
    copy_cosine: float
    copy_share: float
    checkpoints: int
    report_discount: float
    jobs: int
    export_timeout_sec: int
    run_timeout_sec: int


@dataclass(frozen=True)
class VerificationContext:
    """Everything one verification needs.

    Attributes:
        app_root: Restored submission (``streamer`` package, report, experiments).
        trusted_root: Pristine ``runner`` and ``reference`` packages.
        output: Directory for logs and reward files, readable by root only.
        config: Private evaluation settings.
        salt: Fresh random hex string that seeds this evaluation's draws.
    """

    app_root: Path
    trusted_root: Path
    output: Path
    config: Config
    salt: str


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one requirement check."""

    requirement: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    measurements: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    """Aggregate result: mandatory conditions, every check, and the metrics."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


@dataclass(frozen=True)
class RunPlan:
    """One training run of the submission.

    Attributes:
        task: The task plan this run belongs to.
        seed: Seed of the learner key, the simulator and the presentation noise.
        order: Permutation of the padded observation's last axis.
        extra: Number of appended noise dimensions.
        observation_scale: Constant multiplied into observations.
        reward_scale: Constant multiplied into rewards.
    """

    task: TaskPlan
    seed: int
    order: tuple[int, ...]
    extra: int
    observation_scale: float
    reward_scale: float


@dataclass(frozen=True)
class RunOutcome:
    """What one run produced.

    Attributes:
        plan: The run's plan.
        score: Mean return over episodes finishing in the last 10% of steps,
            in the task's own units, or ``None`` for a failed run.
        failure: Why the run failed, if it did.
        limit_problems: Size limits the compiled learner broke.
        rule_flags: Rule tripwires raised during the run, keyed by rule.
        state_keys: Top-level keys of the learner's state.
        seconds: Wall-clock duration of the run.
        steps: Environment steps completed, each observed by the rule checks.
        closest_pair: The state leaf and parameter leaf most often found
            almost perfectly correlated, if any.
        closest_share: Share of the inspected states in which that pair was found.
    """

    plan: RunPlan
    score: float | None
    failure: str | None
    limit_problems: tuple[str, ...]
    rule_flags: Mapping[str, str]
    state_keys: tuple[str, ...]
    seconds: float
    steps: int = 0
    closest_pair: str = ""
    closest_share: float = 0.0
