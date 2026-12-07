"""Decentralized policy tables and behavior policies.

A policy table has shape ``(N, O, A)``: row ``[i, o]`` is agent i's action
distribution when it observes id ``o``. Behavior policies are ε-soft
versions of a target, greedy, or older policy, with one ε per agent.
"""

from __future__ import annotations

import numpy as np

from coop_lab.game import TeamGame


def random_policy(game: TeamGame, rng: np.random.Generator, temperature: float = 1.0) -> np.ndarray:
    """A softmax policy with standard normal logits divided by ``temperature``."""
    logits = rng.standard_normal((game.num_agents, game.num_observations, game.num_actions)) / temperature
    logits -= logits.max(-1, keepdims=True)
    probs = np.exp(logits)
    return probs / probs.sum(-1, keepdims=True)


def uniform_policy(game: TeamGame) -> np.ndarray:
    """Every agent picks uniformly at random."""
    return np.full((game.num_agents, game.num_observations, game.num_actions), 1.0 / game.num_actions)


def greedy_policy(table: np.ndarray) -> np.ndarray:
    """The deterministic policy that takes each row's most likely action (lowest index on ties)."""
    out = np.zeros_like(table)
    np.put_along_axis(out, table.argmax(-1)[..., None], 1.0, axis=-1)
    return out


def epsilon_soft(table: np.ndarray, epsilon: np.ndarray | float) -> np.ndarray:
    """Mix each agent's policy with the uniform policy.

    Args:
        table: ``(N, O, A)`` policy table.
        epsilon: One mixing weight per agent, or a single weight, in [0, 1].

    Returns:
        ``(1 − ε_i) π_i + ε_i / A`` for every agent i, a new array.
    """
    eps = np.broadcast_to(np.asarray(epsilon, dtype=np.float64), (table.shape[0],))[:, None, None]
    return (1.0 - eps) * table + eps / table.shape[-1]


def mix(first: np.ndarray, second: np.ndarray, weight: float) -> np.ndarray:
    """``(1 − weight) · first + weight · second``, e.g. to make an older policy."""
    return (1.0 - weight) * first + weight * second
