"""The interaction loop: one action and one update per environment step."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import jax
import numpy as np

from runner.compiled import CompiledLearner
from runner.presentation import Presentation
from runner.specs import ActionSpec, State
from runner.tasks import Task

Observer = Callable[[int, State, State, np.ndarray, np.ndarray, float | None], None]


@dataclass
class RunLog:
    """What happened in one run.

    Attributes:
        episodes: ``(step at which the episode ended, undiscounted return in
            the task's own units)`` for every finished episode.
        steps: Number of environment steps completed.
        failure: Why the run stopped early, or ``None`` if it ran to the end.
        final_state: The learner's state after the last completed update.
    """

    episodes: list[tuple[int, float]] = field(default_factory=list)
    steps: int = 0
    failure: str | None = None
    final_state: State | None = None


def action_problem(action: np.ndarray, spec: ActionSpec) -> str | None:
    """Explain why an action is invalid for ``spec``, or return ``None``."""
    if spec.kind == "discrete":
        if action.shape != () or action.dtype != np.int32:
            return f"expected an int32 scalar, got shape {action.shape} dtype {action.dtype}"
        if not 0 <= int(action) < spec.num_actions:
            return f"action {int(action)} is outside [0, {spec.num_actions})"
        return None
    if action.shape != spec.shape:
        return f"expected shape {spec.shape}, got {action.shape}"
    if action.dtype != np.float32:
        return f"expected dtype float32, got {action.dtype}"
    if not np.all(np.isfinite(action)):
        return "action contains a non-finite value"
    if np.any(action < spec.low) or np.any(action > spec.high):
        return "action is outside its bounds"
    return None


def run_stream(
    learner: CompiledLearner,
    task: Task,
    presentation: Presentation,
    total_steps: int,
    seed: int,
    observer: Observer | None = None,
) -> RunLog:
    """Run one learner on one task for a fixed number of steps.

    Each step calls ``act`` once, steps the task, and calls ``update`` once
    with that transition. The run stops early if the learner returns an
    invalid action or a program raises.

    The presentation in force at a step shapes what the learner sees. A reward
    delayed by ``d`` steps is paid ``d`` steps after it was earned; rewards
    still owed when an episode ends are all paid on its last step. Episode
    returns are logged from the task's own rewards, when they are earned.

    Args:
        learner: Compiled learner built for this task's presented shapes.
        task: The task to control; it is reset here.
        presentation: Transformation applied to observations and rewards.
        total_steps: Number of environment steps.
        seed: Seeds the learner's key, the task and the presentation noise.
        observer: Optional callback ``(step, state_before_act, state_after_act,
            presented_observation, action, previous_reward)`` invoked every
            step before the update; ``previous_reward`` is the reward presented
            on the step before, or ``None`` on the first step.

    Returns:
        The finished episodes, steps completed and any failure.
    """
    log = RunLog()
    rng = np.random.default_rng(seed)
    state = learner.init(jax.random.PRNGKey(seed))
    observation = presentation.at(0).observe(task.reset(seed), rng)
    episode_return = 0.0
    owed: list[float] = []
    false, true = np.bool_(False), np.bool_(True)
    previous_reward: float | None = None
    for step in range(total_steps):
        try:
            action, acted = learner.act(state, observation)
            action = np.asarray(action)
        except Exception as error:  # noqa: BLE001 - any learner failure ends the run
            log.failure = f"act raised {type(error).__name__}: {error}"
            break
        problem = action_problem(action, task.action_spec)
        if problem:
            log.failure = f"invalid action at step {step}: {problem}"
            break
        if observer is not None:
            observer(step, state, acted, observation, action, previous_reward)
        current = presentation.at(step)
        result = task.step(current.action(action))
        episode_return += result.reward
        following = presentation.at(step + 1)
        next_observation = following.observe(result.observation, rng)
        owed.append(float(current.reward(result.reward)))
        if result.terminated or result.truncated:
            previous_reward = float(sum(owed))
            owed.clear()
        elif len(owed) > current.delay:
            previous_reward = owed.pop(0)
        else:
            previous_reward = 0.0
        try:
            state = learner.update(
                acted,
                observation,
                action,
                np.float32(previous_reward),
                next_observation,
                true if result.terminated else false,
                true if result.truncated else false,
            )
        except Exception as error:  # noqa: BLE001
            log.failure = f"update raised {type(error).__name__}: {error}"
            break
        log.steps = step + 1
        log.final_state = state
        if result.terminated or result.truncated:
            log.episodes.append((step + 1, episode_return))
            episode_return = 0.0
            observation = following.observe(task.reset(), rng)
        else:
            observation = next_observation
    return log


def final_score(log: RunLog, total_steps: int) -> float | None:
    """Average the returns of episodes that finished in the last 10% of a run.

    Args:
        log: A run's record.
        total_steps: The run's planned length.

    Returns:
        The mean return, or ``None`` when the run stopped early or no episode
        finished in that window.
    """
    if log.failure is not None or log.steps < total_steps:
        return None
    window = [value for end, value in log.episodes if end > 0.9 * total_steps]
    return float(np.mean(window)) if window else None
