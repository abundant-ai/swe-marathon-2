"""Typed records passed between the verifier's stages."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class EvaluationError(RuntimeError):
    """The evaluation could not be carried out; no reward may be reported."""


@dataclass(frozen=True)
class GamePlan:
    """One game and the reference points its final score is compared with.

    Attributes:
        name: MinAtar game name, such as ``Breakout``.
        low: Final score of the classic Q(lambda) example, which counts as 0.
        high: Final score of the replay DQN, which counts as 1.
        seeds: The verifier-chosen seeds, one independent learner each.
        probe_seed: Seed of the seed-independence probe's steps and lanes.
        watch_seed: Seed of the rule checks' inspection schedule.
    """

    name: str
    low: float
    high: float
    seeds: tuple[int, ...]
    probe_seed: int
    watch_seed: int

    @property
    def env_id(self) -> str:
        """The framework's environment ID of this game."""
        return f"Gymnax/{self.name}-MinAtar"


@dataclass(frozen=True)
class Config:
    """Private evaluation settings; see ``config.load_config`` for the file format."""

    games: tuple[str, ...]
    anchors: Mapping[str, tuple[float, float]]
    total_steps: int
    seeds: int
    final_fraction: float
    env_kwargs: Mapping[str, Any]
    block_steps: int
    log_interval: int
    probe_every: int
    history: int
    checkpoints: int
    watched_lanes: int
    copy_cosine: float
    copy_share: float
    report_discount: float
    max_method_bytes: int
    max_program_bytes: int
    export_timeout_sec: int
    export_memory_bytes: int
    describe_timeout_sec: int
    run_timeout_sec: int
    jobs: int
    device: str
    cpu_fallback: bool
    allow_unprivileged: bool
    salt: str | None = None


@dataclass(frozen=True)
class VerificationContext:
    """Everything one verification needs.

    Attributes:
        app_root: Restored submission (``method``, ``REPORT.md``, ``experiments``).
        output: Directory for logs and reward files, readable by root only.
        config: Private evaluation settings.
        salt: Hex string that seeds this evaluation's draws.
    """

    app_root: Path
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
class Preset:
    """The submitted preset as the trusted process read it.

    Attributes:
        problems: Reasons the preset cannot be used at all.
        per_game: Settings the preset gives to single games, which rule 4 forbids.
        ignored: Settings the verifier replaces with its own (environment, step count).
        document: The preset the sandbox builds from: the submitted agent settings
            with the verifier's environment settings and step count.
        x64: Whether the preset asks for 64-bit floats.
        common_keys: Top-level keys of the agent configuration, for the record check.
    """

    problems: tuple[str, ...]
    per_game: tuple[str, ...] = ()
    ignored: tuple[str, ...] = ()
    document: Mapping[str, Any] = field(default_factory=dict)
    x64: bool = False
    common_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Description:
    """What the trusted loader read from one game's exported programs.

    Attributes:
        state: Per-seed shape and dtype of every state leaf, by name.
        info: Names of the info scalars ``update`` returns.
        bytes: Size of the program directory.
        constant_bytes: Size of the constants embedded in the programs.
        constant_source: ``"mlir"`` when measured, ``"file_size"`` for the upper bound.
        scalars: Distinct scalar float constants found in the programs' text.
        carry_action: The manifest's ``carry_action_across_reset``.
        obs_shape: The game's observation shape.
        n_actions: The game's number of actions.
    """

    state: Mapping[str, tuple[tuple[int, ...], str]]
    info: tuple[str, ...]
    bytes: int
    constant_bytes: int
    constant_source: str
    scalars: tuple[float, ...]
    carry_action: bool
    obs_shape: tuple[int, ...]
    n_actions: int


@dataclass(frozen=True)
class GameOutcome:
    """What one game's training run produced.

    Attributes:
        plan: The game's plan.
        failure: Why the run produced no usable result, if it did not.
        finals: Per seed, the mean return of the episodes that ended in the final
            part of the run, or ``None`` when none ended there.
        episodes: Per seed, the number of episodes behind ``finals``.
        diverged: Seed to the first step at which its state or action was not finite
            or its action was out of range.
        probe: The seed-independence probe's record from ``status.json``.
        rule_flags: Rule tripwires raised during the run, keyed by rule.
        rule_notes: What the rule checks measured, for the evidence file.
        state_keys: Top-level keys of the agent state.
        steps: Environment steps completed.
        seconds: Wall-clock duration of the run.
        device: The JAX device the run used.
    """

    plan: GamePlan
    failure: str | None = None
    finals: tuple[float | None, ...] = ()
    episodes: tuple[int, ...] = ()
    diverged: Mapping[str, int] = field(default_factory=dict)
    probe: Mapping[str, Any] = field(default_factory=dict)
    rule_flags: Mapping[str, str] = field(default_factory=dict)
    rule_notes: Mapping[str, Any] = field(default_factory=dict)
    state_keys: tuple[str, ...] = ()
    steps: int = 0
    seconds: float = 0.0
    device: str = ""
