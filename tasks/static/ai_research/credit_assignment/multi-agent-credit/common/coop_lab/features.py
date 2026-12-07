"""State and observation features.

State features are rows of an ``(S, d_s)`` table:

* ``one_hot``: the joint state's indicator, d_s = S (games with at most
  ``ONE_HOT_LIMIT`` states).
* ``factored``: one indicator per state factor, concatenated; d_s is the sum
  of the factor sizes. Distinct states have distinct rows, but a linear
  function of these features is additive over factors.
* ``aliased``: random Gaussian projections of dimension ``dim``; a fraction
  ``alias`` of the states copy another state's row exactly, so those states
  cannot be told apart.

Observation features are rows of an ``(N, O, d_o)`` table, one row per
agent and observation id. In fully observed games an agent's observation is
the joint state, and its features are the state features. Otherwise they
are ``one_hot`` over the observation ids or ``random`` Gaussian projections.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from coop_lab.game import TeamGame, state_digits

ONE_HOT_LIMIT = 1024
STATE_KINDS = ("one_hot", "factored", "aliased")


@dataclass(frozen=True)
class FeatureMaps:
    """Feature tables of one game instance.

    Attributes:
        states: ``(S, d_s)`` state features.
        observations: ``(N, O, d_o)`` observation features.
    """

    states: np.ndarray
    observations: np.ndarray


def fully_observed(game: TeamGame) -> bool:
    """Whether every agent's observation id is the joint state id."""
    return game.num_observations == game.num_states and bool(
        np.all(game.observations == np.arange(game.num_states)[:, None]))


def state_features(game: TeamGame, kind: str, dim: int = 64, alias: float = 0.25, seed: int = 0) -> np.ndarray:
    """Build the state feature table.

    Args:
        game: The game.
        kind: One of ``STATE_KINDS``.
        dim: Dimension of ``aliased`` features.
        alias: Fraction of states that copy another state's ``aliased`` row.
        seed: Seed of the projections and the aliasing.

    Returns:
        ``(S, d_s)`` float64 table.

    Raises:
        ValueError: Unknown kind, or ``one_hot`` on a game above ``ONE_HOT_LIMIT`` states.
    """
    S = game.num_states
    if kind == "one_hot":
        if S > ONE_HOT_LIMIT:
            raise ValueError(f"one_hot features need at most {ONE_HOT_LIMIT} states, not {S}")
        return np.eye(S)
    if kind == "factored":
        z = state_digits(game)
        return np.concatenate([np.eye(c)[z[:, m]] for m, c in enumerate(game.factor_sizes)], axis=1)
    if kind == "aliased":
        rng = np.random.default_rng(seed)
        table = rng.standard_normal((S, dim)) / np.sqrt(dim)
        copies = rng.random(S) < alias
        table[copies] = table[rng.integers(S, size=int(copies.sum()))]
        return table
    raise ValueError(f"unknown state feature kind {kind!r}")


def observation_features(game: TeamGame, states: np.ndarray, kind: str = "one_hot", dim: int = 16,
                         seed: int = 0) -> np.ndarray:
    """Build the observation feature table.

    Args:
        game: The game.
        states: Its ``(S, d_s)`` state features, used when the game is fully observed.
        kind: ``"one_hot"`` or ``"random"``, used when it is not.
        dim: Dimension of ``random`` features.
        seed: Seed of the projections.

    Returns:
        ``(N, O, d_o)`` float64 table.
    """
    N = game.num_agents
    if fully_observed(game):
        return np.repeat(states[None], N, axis=0)
    if kind == "one_hot":
        return np.repeat(np.eye(game.num_observations)[None], N, axis=0)
    if kind == "random":
        rng = np.random.default_rng(seed)
        return rng.standard_normal((N, game.num_observations, dim)) / np.sqrt(dim)
    raise ValueError(f"unknown observation feature kind {kind!r}")


def make_features(game: TeamGame, state_kind: str, obs_kind: str = "one_hot", dim: int = 64, obs_dim: int = 16,
                  alias: float = 0.25, seed: int = 0) -> FeatureMaps:
    """Both feature tables of an instance (see :func:`state_features` and :func:`observation_features`)."""
    states = state_features(game, state_kind, dim, alias, seed)
    return FeatureMaps(states, observation_features(game, states, obs_kind, obs_dim, seed + 1))
