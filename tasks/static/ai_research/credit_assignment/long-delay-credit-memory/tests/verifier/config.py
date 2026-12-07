"""Verifier settings from ``grade_config.json`` and the environment."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from verifier.contracts import EvaluationError

CONFIG_PATH = Path(__file__).with_name("grade_config.json")


@dataclass(frozen=True)
class Limits:
    """Per-run limits of one quarter of the machine, and verifier-side slack."""

    base_seconds: float
    seconds_per_kstep: float
    time_slack: float
    rss_bytes: int
    step_seconds: float
    step_slack: float
    unit_test_seconds: float
    cores_per_slot: int
    workers: int
    device: str  # "cpu" or "gpu"
    gpu_percent: int
    gpu_memory: str
    eval_episodes: int
    eval_envs: int
    episode_budget: int
    num_envs: int

    def run_seconds(self, max_episode_steps: int) -> float:
        """Wall-clock limit of one training run, with the verifier's slack."""
        return (self.base_seconds + self.seconds_per_kstep * max_episode_steps / 1000.0) * self.time_slack


@dataclass(frozen=True)
class Scoring:
    """Reward weights and thresholds."""

    weights: dict[str, float]
    solved_threshold: float
    rungs: tuple[int, ...]
    top_rung: int
    min_reference_frontier: int
    seeds: int
    max_diagnosed_failures: int
    repro_instances: int
    repro_max_steps: int
    repro_margin: float
    overstatement_fraction: float
    label_disagreement_fraction: float


@dataclass(frozen=True)
class JudgeSettings:
    """LLM judge settings. The model name comes from ``JUDGE_MODEL``, never from a file."""

    model: str
    reasoning: str
    request_timeout_sec: float
    request_retries: int
    repair_retries: int
    max_output_tokens: int
    samples: int


@dataclass(frozen=True)
class Config:
    limits: Limits
    scoring: Scoring
    judge: JudgeSettings
    raw: dict[str, Any]


def load(path: Path = CONFIG_PATH, overrides: dict[str, Any] | None = None) -> Config:
    """Read the configuration; ``overrides`` replace entries of the ``limits`` section."""
    raw = json.loads(path.read_text())
    limits = dict(raw["limits"], **(overrides or {}))
    scoring = dict(raw["scoring"])
    scoring["rungs"] = tuple(scoring["rungs"])
    judge = dict(raw["judge"])
    judge["model"] = os.environ.get("JUDGE_MODEL", "")
    return Config(Limits(**limits), Scoring(**scoring), JudgeSettings(**judge), raw)


def require_judge_model(settings: JudgeSettings) -> None:
    """Raise when judges are needed but no model is configured.

    Raises:
        EvaluationError: ``JUDGE_MODEL`` is not set.
    """
    if not settings.model:
        raise EvaluationError("JUDGE_MODEL is not set; the judges cannot run")
