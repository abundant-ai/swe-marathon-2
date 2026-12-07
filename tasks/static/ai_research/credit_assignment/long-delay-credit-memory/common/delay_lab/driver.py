"""Train an agent on one instance under the standard budget, then evaluate it."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from delay_lab.envs import InstanceEnv
from delay_lab.evaluation import EVAL_ENVS, EVAL_EPISODES, EvaluationResult, evaluate
from delay_lab.instance import Instance
from delay_lab.types import Policy, TaskSpec, VecEnv

EPISODE_BUDGET = 3000
NUM_ENVS = 64
STEP_LIMIT_SECONDS = 0.005  # per Policy.step call with 256 copies


def run_time_limit(max_episode_steps: int) -> float:
    """Wall-clock limit of one training run, in seconds: 1 minute plus 4 minutes per 1,000 steps."""
    return 60.0 + 240.0 * max_episode_steps / 1000.0


@dataclass(frozen=True)
class RunResult:
    """One training run and its evaluation.

    Attributes:
        train_seconds: Wall time of ``train``.
        episodes_used: Finished training episodes.
        evaluation: The trained policy's evaluation.
    """

    train_seconds: float
    episodes_used: int
    evaluation: EvaluationResult


def train_and_evaluate(train: Callable[[TaskSpec, VecEnv, int], Policy], instance: Instance, seed: int,
                       episodes: int = EVAL_EPISODES, budget: int = EPISODE_BUDGET,
                       num_envs: int = NUM_ENVS) -> RunResult:
    """Train with ``train(spec, env, seed)`` on a fresh environment and evaluate the result.

    Does not enforce the time limit; ``delay_lab.launch`` runs this in a
    separate, limited process.
    """
    env = InstanceEnv(instance, num_envs, seed=seed, episode_budget=budget)
    start = time.perf_counter()
    policy = train(instance.spec(num_envs, budget), env, seed)
    seconds = time.perf_counter() - start
    result = evaluate(policy, instance, episodes=episodes, num_envs=EVAL_ENVS, seed=10_000 + seed)
    return RunResult(seconds, env.episodes_finished, result)
