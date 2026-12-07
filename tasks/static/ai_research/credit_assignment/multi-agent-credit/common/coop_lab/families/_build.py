"""Helpers the family modules share for tabulating factored games."""

from __future__ import annotations

import numpy as np

from coop_lab.game import Factor, RewardTerm, TeamGame, all_joint_actions, decode, validate


def one_hot_next(values: np.ndarray, card: int) -> np.ndarray:
    """Deterministic factor table from next values.

    Args:
        values: ``(S, J)`` int next value of the factor for each state and scope action.
        card: Factor cardinality.

    Returns:
        ``(S, J, card)`` one-hot probabilities.
    """
    out = np.zeros(values.shape + (card,))
    np.put_along_axis(out, values[..., None].astype(np.int64), 1.0, axis=-1)
    return out


def scope_actions(size: int, num_actions: int) -> np.ndarray:
    """``(A**size, size)`` actions of every scope action, in scope order."""
    return all_joint_actions(size, num_actions)


def fully_observed(num_states: int, num_agents: int) -> tuple[np.ndarray, int]:
    """Observation ids for a fully observed game: every agent sees the joint state id."""
    return np.repeat(np.arange(num_states)[:, None], num_agents, axis=1), num_states


def digits(sizes: tuple[int, ...]) -> np.ndarray:
    """``(S, M)`` factor values of every joint state."""
    return decode(np.arange(int(np.prod(sizes))), sizes)


def finish(name: str, num_agents: int, num_actions: int, sizes: tuple[int, ...], factors: list[Factor],
           rewards: list[RewardTerm], end_prob: np.ndarray, terminal: np.ndarray, start: np.ndarray,
           observations: np.ndarray, num_observations: int, gamma: float, reward_noise: float = 0.0,
           info: dict | None = None) -> TeamGame:
    """Assemble and validate a game; drop reward terms that are identically zero."""
    kept = [r for r in rewards if np.any(r.table != 0.0)]
    game = TeamGame(name=name, num_agents=num_agents, num_actions=num_actions, factor_sizes=tuple(int(s) for s in sizes),
                    factors=tuple(factors), rewards=tuple(kept), end_prob=np.asarray(end_prob, dtype=np.float64),
                    terminal=np.asarray(terminal, dtype=bool), start=np.asarray(start, dtype=np.float64),
                    observations=np.asarray(observations, dtype=np.int64), num_observations=int(num_observations),
                    gamma=float(gamma), reward_noise=float(reward_noise), info=dict(info or {}))
    validate(game)
    return game


def uniform_start(live: np.ndarray) -> np.ndarray:
    """Uniform distribution over the states where ``live`` is true."""
    start = live.astype(np.float64)
    return start / start.sum()
