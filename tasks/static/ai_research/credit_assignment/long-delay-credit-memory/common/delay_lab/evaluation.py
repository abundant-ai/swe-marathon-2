"""Run a trained policy on an instance and summarize its returns and decisions."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from delay_lab.envs import InstanceEnv
from delay_lab.instance import Instance
from delay_lab.types import Policy

EVAL_EPISODES = 1000
EVAL_ENVS = 256


@dataclass(frozen=True)
class EvaluationResult:
    """Summary of a policy's evaluation episodes.

    Attributes:
        returns: Expected undiscounted return of each evaluation episode given
            its trajectory: the sum of each step's mean reward given the latent
            state and the action, without the Gaussian reward noise. Its mean
            is an unbiased estimate of the policy's expected return with much
            lower variance than the sampled return when distractor rewards are noisy.
        sampled_returns: The sampled undiscounted return of each episode, noise included.
        mean_return: Mean of ``returns``.
        stderr: Standard error of ``mean_return``.
        normalized_return: ``(mean_return - R_chance) / (R* - R_chance)``.
        normalized_stderr: Standard error of ``normalized_return``.
        decision_accuracy: Fraction of episodes whose first delayed decision
            took the optimal option (NaN if no episode reached it).
        decision_reached: Fraction of episodes that reached the delayed decision.
        accuracy_by_cue: Decision accuracy for each cue value, for families with a cue.
        value_gap: Mean, over first delayed decisions, of the policy's own value
            of the optimal option minus its best value of another option.
        value_gap_stderr: Standard error of ``value_gap``.
        exact_gap: The exact gap, from the instance's latent model.
        step_seconds: Wall time of each ``Policy.step`` call, in seconds.
    """

    returns: np.ndarray
    sampled_returns: np.ndarray
    mean_return: float
    stderr: float
    normalized_return: float
    normalized_stderr: float
    decision_accuracy: float
    decision_reached: float
    accuracy_by_cue: dict[int, float]
    value_gap: float
    value_gap_stderr: float
    exact_gap: float
    step_seconds: list[float] = field(default_factory=list)


def _checked(actions: object, values: object, n: int, num_actions: int) -> tuple[np.ndarray, np.ndarray]:
    """Validate a ``Policy.step`` reply; raise ``ValueError`` on wrong shapes, types, or non-finite values."""
    actions = np.asarray(actions)
    values = np.asarray(values)
    if actions.shape != (n,) or not np.issubdtype(actions.dtype, np.integer):
        raise ValueError(f"policy actions must be integers of shape ({n},), got {actions.dtype} {actions.shape}")
    if actions.min(initial=0) < 0 or actions.max(initial=0) >= num_actions:
        raise ValueError("policy returned an action out of range")
    if values.shape != (n, num_actions) or not np.issubdtype(values.dtype, np.floating):
        raise ValueError(f"policy values must be floats of shape ({n}, {num_actions}), got {values.shape}")
    if not np.all(np.isfinite(values)):
        raise ValueError("policy returned non-finite action values")
    return actions.astype(np.int64), values.astype(np.float64)


def _option_values(values: np.ndarray, action_map: np.ndarray, options: tuple[int, ...]) -> np.ndarray:
    """Best agent value of each semantic decision option, shape ``(n, len(options))``."""
    cols = []
    for option in options:
        index = np.flatnonzero(action_map == option)
        cols.append(values[:, index].max(axis=1) if len(index) else np.full(len(values), -np.inf))
    return np.stack(cols, axis=1)


def evaluate(policy: Policy, instance: Instance, episodes: int = EVAL_EPISODES, num_envs: int = EVAL_ENVS,
             seed: int = 0, clock=None) -> EvaluationResult:
    """Run ``episodes`` episodes of ``policy`` on ``instance`` without learning.

    Episodes run in waves of ``num_envs`` copies; each copy contributes the
    first episode it finishes in a wave, so long and short episodes are
    counted alike. The policy is reset at the start of every wave.

    Args:
        policy: A trained policy.
        instance: The instance to run.
        episodes: Number of evaluation episodes.
        num_envs: Copies per wave.
        seed: Seed of the evaluation environment.
        clock: Optional zero-argument function returning seconds, used to time
            ``Policy.step`` calls; ``time.perf_counter`` if ``None``.

    Returns:
        The summary, with per-episode returns and decision statistics.

    Raises:
        ValueError: The policy returned malformed actions or values.
    """
    import time
    clock = clock or time.perf_counter
    exact = instance.exact()
    action_map = instance.action_map()
    options = instance.family.decision_options()
    returns: list[np.ndarray] = []
    sampled: list[np.ndarray] = []
    gaps, correct, cues = [], [], []
    reached = 0
    step_seconds: list[float] = []
    waves = math.ceil(episodes / num_envs)
    for wave in range(waves):
        env = InstanceEnv(instance, num_envs, seed=seed * 1_000_003 + wave)
        obs = env.reset()
        policy.reset(num_envs)
        prev_a = np.full(num_envs, -1, np.int64)
        prev_r = np.zeros(num_envs, np.float32)
        total = np.zeros(num_envs)
        total_sampled = np.zeros(num_envs)
        active = np.ones(num_envs, bool)
        decided = np.zeros(num_envs, bool)
        while active.any():
            at_decision = env.decision_mask() & active & ~decided
            cue = instance.family.cue(env.latent)
            best = instance.family.correct_option(env.latent)
            start = clock()
            reply = policy.step(obs, prev_a, prev_r)
            step_seconds.append(clock() - start)
            if not isinstance(reply, tuple) or len(reply) != 2:
                raise ValueError("policy.step must return (actions, values)")
            actions, values = _checked(reply[0], reply[1], num_envs, instance.num_actions)
            if at_decision.any():
                idx = np.flatnonzero(at_decision)
                option_values = _option_values(values[idx], action_map, options)
                for row, i in enumerate(idx):
                    k = options.index(int(best[i]))
                    others = np.delete(option_values[row], k)
                    gaps.append(option_values[row, k] - others.max())
                    correct.append(int(action_map[actions[i]]) == int(best[i]))
                    cues.append(int(cue[i]))
                decided |= at_decision
                reached += len(idx)
            obs, rewards, dones = env.step(actions)
            total += np.where(active, env.last_mean_rewards, 0.0)
            total_sampled += np.where(active, rewards, 0.0)
            finished = dones & active
            if finished.any():
                returns.append(total[finished].copy())
                sampled.append(total_sampled[finished].copy())
                active &= ~dones
            prev_a = np.where(dones, -1, actions)
            prev_r = np.where(dones, 0.0, rewards).astype(np.float32)
    flat = np.concatenate(returns)[:episodes]
    flat_sampled = np.concatenate(sampled)[:episodes]
    mean = float(flat.mean())
    stderr = float(flat.std(ddof=1) / math.sqrt(len(flat))) if len(flat) > 1 else math.inf
    span = exact.optimal_return - exact.chance_return
    by_cue: dict[int, float] = {}
    if cues and min(cues) >= 0:
        arr_c, arr_ok = np.array(cues), np.array(correct)
        by_cue = {int(c): float(arr_ok[arr_c == c].mean()) for c in np.unique(arr_c)}
    gap_arr = np.array(gaps, dtype=float)
    finite = gap_arr[np.isfinite(gap_arr)]
    return EvaluationResult(
        returns=flat, sampled_returns=flat_sampled, mean_return=mean, stderr=stderr, normalized_return=exact.normalized(mean),
        normalized_stderr=stderr / span,
        decision_accuracy=float(np.mean(correct)) if correct else math.nan,
        decision_reached=reached / (waves * num_envs), accuracy_by_cue=by_cue,
        value_gap=float(finite.mean()) if len(finite) else math.nan,
        value_gap_stderr=float(finite.std(ddof=1) / math.sqrt(len(finite))) if len(finite) > 1 else math.nan,
        exact_gap=exact.decision_gap, step_seconds=step_seconds)
