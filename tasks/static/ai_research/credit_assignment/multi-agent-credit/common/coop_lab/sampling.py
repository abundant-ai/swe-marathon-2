"""Batched episode sampling under decentralized behavior policies.

``sample_trajectories`` simulates a batch of episodes and returns their joint
state ids, actions, and per-step rewards. ``to_episode`` turns one trajectory
into the ``Episode`` a learner sees: features instead of state ids, delivered
instead of per-step rewards, and the behavior and target distributions at
every step.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from coop_lab.delivery import Delivery, deliver
from coop_lab.features import FeatureMaps
from coop_lab.game import TeamGame, encode, mean_reward, scope_action_index
from coop_lab.types import Episode

MAX_STEPS = 50_000


@dataclass(frozen=True)
class Trajectory:
    """One simulated episode before featurization.

    Attributes:
        states: ``(T+1,)`` joint-state ids.
        actions: ``(T, N)`` actions.
        rewards: ``(T,)`` per-step rewards r_t (noise included).
        discounts: ``(T,)`` discounts, 0 on the terminal transition.
    """

    states: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    discounts: np.ndarray


def _sample_rows(probs: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Draw one index per row of a ``(..., K)`` array of distributions."""
    u = rng.random(probs.shape[:-1])[..., None]
    out = (np.cumsum(probs, axis=-1) < u).sum(axis=-1)
    return np.minimum(out, probs.shape[-1] - 1)


def sample_trajectories(game: TeamGame, behavior: np.ndarray, count: int, rng: np.random.Generator,
                        start_states: np.ndarray | None = None, max_steps: int = MAX_STEPS) -> list[Trajectory]:
    """Simulate ``count`` episodes in parallel.

    Args:
        game: The game.
        behavior: ``(N, O, A)`` behavior policy table.
        count: Number of episodes.
        rng: Source of randomness; advanced by the call.
        start_states: Optional ``(count,)`` start states; default draws from ``game.start``.
        max_steps: Safety cap on episode length.

    Returns:
        The trajectories, in order.

    Raises:
        RuntimeError: An episode ran past ``max_steps``.
    """
    N, A = game.num_agents, game.num_actions
    agents = np.arange(N)
    s = rng.choice(game.num_states, size=count, p=game.start) if start_states is None else np.asarray(start_states)
    alive = np.ones(count, dtype=bool)
    states, actions, rewards, discounts = [s.copy()], [], [], []
    for _ in range(max_steps):
        obs = game.observations[s]
        a = _sample_rows(behavior[agents[None, :], obs], rng)
        digits = np.empty((count, len(game.factor_sizes)), dtype=np.int64)
        for m, factor in enumerate(game.factors):
            digits[:, m] = _sample_rows(factor.table[s, scope_action_index(a, factor.scope, A)], rng)
        nxt = encode(digits, game.factor_sizes)
        r = mean_reward(game, s, a)
        if game.reward_noise > 0:
            r = r + game.reward_noise * rng.standard_normal(count)
        ends = (rng.random(count) < game.end_prob[s]) | game.terminal[nxt]
        actions.append(a)
        rewards.append(r)
        discounts.append(np.where(ends, 0.0, game.gamma))
        states.append(nxt)
        alive_before = alive.copy()
        alive &= ~ends
        s = np.where(alive_before, nxt, s)
        if not alive.any():
            break
    else:
        raise RuntimeError(f"an episode exceeded {max_steps} steps")
    S, Aa, R, D = (np.stack(x) for x in (states, actions, rewards, discounts))
    out = []
    for b in range(count):
        T = int(np.argmax(D[:, b] == 0.0)) + 1
        out.append(Trajectory(states=S[: T + 1, b].copy(), actions=Aa[:T, b].copy(), rewards=R[:T, b].copy(),
                              discounts=D[:T, b].copy()))
    return out


def to_episode(trajectory: Trajectory, game: TeamGame, features: FeatureMaps, behavior: np.ndarray,
               target: np.ndarray | None, delivery: Delivery) -> Episode:
    """Featurize one trajectory and deliver its rewards.

    Args:
        trajectory: The simulated episode.
        game: Its game.
        features: The instance's feature tables.
        behavior: ``(N, O, A)`` behavior table used to sample it.
        target: ``(N, O, A)`` target table in evaluation mode, ``None`` in control mode.
        delivery: Reward delivery mode.

    Returns:
        The learner-facing episode; every array is a fresh copy.
    """
    agents = np.arange(game.num_agents)
    obs = game.observations[trajectory.states]
    return Episode(
        states=features.states[trajectory.states].astype(np.float64),
        observations=features.observations[agents[None, :], obs].astype(np.float64),
        actions=trajectory.actions.astype(np.int64),
        behavior_probs=behavior[agents[None, :], obs].astype(np.float64),
        target_probs=None if target is None else target[agents[None, :], obs].astype(np.float64),
        rewards=deliver(trajectory.rewards, game.gamma, delivery),
        discounts=trajectory.discounts.astype(np.float64),
    )
