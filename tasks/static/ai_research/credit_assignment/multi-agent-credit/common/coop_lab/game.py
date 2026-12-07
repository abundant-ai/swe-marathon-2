"""Factored cooperative stochastic games with a finite joint state.

A joint state is a tuple of factor values ``(z_1, ..., z_M)`` numbered in mixed
radix, with factor 0 most significant. Each factor moves on its own given the
current joint state and the actions of the agents in its scope:

    P(s' | s, a) = Π_m P_m(z'_m | s, a_{D_m}).

The team reward is a sum of terms, each a function of the joint state and the
actions of the agents in its scope:

    r(s, a) = Σ_k R_k(s, a_{E_k}),

plus zero-mean Gaussian noise with standard deviation ``reward_noise`` when
episodes are sampled. After the team acts in ``s``, the episode ends with
probability ``end_prob[s]``; it also ends when the next state is marked
``terminal``. A terminal transition has discount 0, so

    Q^π(s, a) = r(s, a) + γ (1 − end_prob[s]) Σ_{s'} P(s' | s, a) V^π(s'),

with V^π = 0 on terminal states. Each agent observes a local observation id,
a deterministic function of the joint state; observation noise, where a game
has it, is part of the state's dynamics.

Joint actions are numbered with agent 0 most significant. A scope's actions
are numbered the same way over the agents of the scope, in scope order.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Factor:
    """One state factor's transition table.

    Attributes:
        scope: Agents whose actions affect this factor, in increasing order.
        table: ``(S, A**len(scope), card)`` probabilities of the factor's next
            value given the current joint state and the scope's actions.
    """

    scope: tuple[int, ...]
    table: np.ndarray


@dataclass(frozen=True)
class RewardTerm:
    """One additive reward term.

    Attributes:
        scope: Agents whose actions this term depends on, in increasing order.
        table: ``(S, A**len(scope))`` mean reward.
    """

    scope: tuple[int, ...]
    table: np.ndarray


@dataclass(frozen=True)
class TeamGame:
    """A cooperative game with a factored finite joint state.

    Attributes:
        name: Family and parameters, for logs.
        num_agents: N.
        num_actions: A, the same for every agent.
        factor_sizes: Cardinality of each state factor; S is their product.
        factors: One transition table per factor, in factor order.
        rewards: Additive reward terms.
        end_prob: ``(S,)`` probability that the episode ends after acting.
        terminal: ``(S,)`` bool; entering such a state ends the episode.
        start: ``(S,)`` start distribution, zero on terminal states.
        observations: ``(S, N)`` int local observation id of each agent.
        num_observations: Number of observation ids per agent, O.
        gamma: Discount factor.
        reward_noise: Standard deviation of the sampled reward noise.
        info: Free-form family parameters, for logs.
    """

    name: str
    num_agents: int
    num_actions: int
    factor_sizes: tuple[int, ...]
    factors: tuple[Factor, ...]
    rewards: tuple[RewardTerm, ...]
    end_prob: np.ndarray
    terminal: np.ndarray
    start: np.ndarray
    observations: np.ndarray
    num_observations: int
    gamma: float
    reward_noise: float = 0.0
    info: dict = field(default_factory=dict)

    @property
    def num_states(self) -> int:
        """S, the number of joint states."""
        return int(np.prod(self.factor_sizes))

    @property
    def num_joint_actions(self) -> int:
        """A**N."""
        return int(self.num_actions) ** int(self.num_agents)


def strides(sizes: tuple[int, ...]) -> np.ndarray:
    """Mixed-radix place values for ``sizes``, most significant first.

    Args:
        sizes: Cardinalities, each at least 1.

    Returns:
        int64 array ``w`` with ``index = Σ_m value_m · w_m``.
    """
    out = np.ones(len(sizes), dtype=np.int64)
    for m in range(len(sizes) - 2, -1, -1):
        out[m] = out[m + 1] * sizes[m + 1]
    return out


def decode(index: np.ndarray, sizes: tuple[int, ...]) -> np.ndarray:
    """Mixed-radix digits of each index.

    Args:
        index: Integer array of any shape, values in ``[0, Π sizes)``.
        sizes: Digit cardinalities, most significant first.

    Returns:
        int64 array of shape ``index.shape + (len(sizes),)``.
    """
    index = np.asarray(index, dtype=np.int64)
    w = strides(sizes)
    return (index[..., None] // w) % np.asarray(sizes, dtype=np.int64)


def encode(digits: np.ndarray, sizes: tuple[int, ...]) -> np.ndarray:
    """Inverse of :func:`decode` along the last axis."""
    return np.asarray(digits, dtype=np.int64) @ strides(sizes)


def state_digits(game: TeamGame) -> np.ndarray:
    """``(S, M)`` factor values of every joint state."""
    return decode(np.arange(game.num_states), game.factor_sizes)


def scope_action_index(actions: np.ndarray, scope: tuple[int, ...], num_actions: int) -> np.ndarray:
    """Index of the scope's actions within each joint action.

    Args:
        actions: ``(..., N)`` int per-agent actions.
        scope: Agents of the scope, in order.
        num_actions: A.

    Returns:
        int64 array of shape ``actions.shape[:-1]``; 0 for an empty scope.
    """
    actions = np.asarray(actions, dtype=np.int64)
    out = np.zeros(actions.shape[:-1], dtype=np.int64)
    for agent in scope:
        out = out * num_actions + actions[..., agent]
    return out


def joint_index(actions: np.ndarray, num_actions: int) -> np.ndarray:
    """Joint action number of per-agent actions ``(..., N)``."""
    return scope_action_index(actions, tuple(range(np.asarray(actions).shape[-1])), num_actions)


def all_joint_actions(num_agents: int, num_actions: int) -> np.ndarray:
    """``(A**N, N)`` per-agent actions of every joint action, in joint order."""
    return decode(np.arange(num_actions ** num_agents), (num_actions,) * num_agents)


def mean_reward(game: TeamGame, states: np.ndarray, actions: np.ndarray) -> np.ndarray:
    """Mean team reward r(s, a) for paired states and per-agent actions.

    Args:
        game: The game.
        states: int array of joint-state indices, any shape ``B``.
        actions: ``B + (N,)`` per-agent actions.

    Returns:
        float64 array of shape ``B``.
    """
    states = np.asarray(states, dtype=np.int64)
    out = np.zeros(states.shape, dtype=np.float64)
    for term in game.rewards:
        out += term.table[states, scope_action_index(actions, term.scope, game.num_actions)]
    return out


def validate(game: TeamGame, atol: float = 1e-9) -> None:
    """Check shapes, probabilities, and that every start state is live.

    Called by the family builders before returning a game.

    Raises:
        ValueError: A table has the wrong shape or is not a distribution.
    """
    S, A = game.num_states, game.num_actions
    if len(game.factors) != len(game.factor_sizes):
        raise ValueError("one transition table per factor is required")
    for m, (factor, card) in enumerate(zip(game.factors, game.factor_sizes, strict=True)):
        if tuple(sorted(set(factor.scope))) != tuple(factor.scope):
            raise ValueError(f"factor {m} scope must be sorted and unique")
        if factor.table.shape != (S, A ** len(factor.scope), card):
            raise ValueError(f"factor {m} table has shape {factor.table.shape}")
        if np.any(factor.table < -atol) or not np.allclose(factor.table.sum(-1), 1.0, atol=1e-7):
            raise ValueError(f"factor {m} rows are not distributions")
    for k, term in enumerate(game.rewards):
        if term.table.shape != (S, A ** len(term.scope)) or not np.all(np.isfinite(term.table)):
            raise ValueError(f"reward term {k} has shape {term.table.shape} or non-finite values")
    for name, arr, shape in (("end_prob", game.end_prob, (S,)), ("terminal", game.terminal, (S,)),
                             ("start", game.start, (S,)), ("observations", game.observations, (S, game.num_agents))):
        if arr.shape != shape:
            raise ValueError(f"{name} has shape {arr.shape}, expected {shape}")
    if np.any((game.end_prob < 0) | (game.end_prob > 1)):
        raise ValueError("end_prob must lie in [0, 1]")
    if not np.isclose(game.start.sum(), 1.0) or np.any(game.start[game.terminal] > 0):
        raise ValueError("start must be a distribution over live states")
    if game.observations.min() < 0 or game.observations.max() >= game.num_observations:
        raise ValueError("observation ids out of range")
    if not 0 < game.gamma <= 1:
        raise ValueError("gamma must lie in (0, 1]")
