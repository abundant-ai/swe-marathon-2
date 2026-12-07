"""``coalition``: the reward is a set function of which agents work.

Each round every agent chooses to shirk (action 0) or work (action 1); with
three actions, action 2 is half effort. A demand level in {0, 1, 2} follows a
sticky Markov chain and sets each agent's contribution weight. With effort
x_i in {0, 0.5, 1}, weights w_i, and costs c_i, the round's reward is

* ``additive``: Σ_i w_i x_i
* ``substitutes``: max_i w_i x_i (any one worker suffices)
* ``complements``: (Σ_i w_i) Π_i x_i (everyone is needed)
* ``null``: additive over a random half of the agents; the rest are null players

minus Σ_i c_i x_i, plus Gaussian noise of standard deviation ``noise``.
Every agent observes the round and the demand.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import digits, finish, fully_observed, scope_actions
from coop_lab.game import Factor, RewardTerm, TeamGame

STRUCTURES = ("additive", "substitutes", "complements", "null")


def set_value(structure: str, effort: np.ndarray, weights: np.ndarray, relevant: np.ndarray) -> np.ndarray:
    """Team payoff for each effort profile.

    Args:
        structure: One of ``STRUCTURES``.
        effort: ``(J, N)`` effort of each agent in each joint action.
        weights: ``(N,)`` contribution weights.
        relevant: ``(N,)`` bool, agents that count under ``null``.

    Returns:
        ``(J,)`` payoffs before costs.
    """
    if structure == "additive":
        return effort @ weights
    if structure == "substitutes":
        return (effort * weights).max(axis=1)
    if structure == "complements":
        return weights.sum() * effort.prod(axis=1)
    if structure == "null":
        return effort @ (weights * relevant)
    raise ValueError(f"unknown coalition structure {structure!r}")


def make_coalition(num_agents: int = 3, structure: str = "complements", rounds: int = 10, num_actions: int = 2,
                   noise: float = 0.0, gamma: float = 0.99, seed: int = 0) -> TeamGame:
    """Build a coalition game.

    Args:
        num_agents: N, 2 to 8.
        structure: Set-function structure, one of ``STRUCTURES``.
        rounds: Episode length.
        num_actions: 2, or 3 with half effort.
        noise: Reward noise standard deviation σ, 0 to 1.
        gamma: Discount factor.
        seed: Seed of weights, costs, and the demand chain.

    Returns:
        The game.
    """
    if not 2 <= num_agents <= 8 or num_actions not in (2, 3) or rounds < 1:
        raise ValueError("coalition needs 2-8 agents, 2 or 3 actions, and at least one round")
    rng = np.random.default_rng(seed)
    N, A = num_agents, num_actions
    sizes = (rounds + 1, 3)
    z = digits(sizes)
    rnd, demand = z[:, 0], z[:, 1]
    S = len(z)
    stay = 0.8
    demand_next = np.full((3, 3), (1 - stay) / 3) + stay * np.eye(3)
    trans_round = np.zeros((S, 1, rounds + 1))
    trans_round[np.arange(S), 0, np.minimum(rnd + 1, rounds)] = 1.0
    trans_demand = demand_next[demand][:, None, :]
    acts = scope_actions(N, A)
    effort = np.where(acts == 1, 1.0, np.where(acts == 2, 0.5, 0.0))
    weights = rng.uniform(0.5, 1.5, size=(3, N)) * np.array([[0.5], [1.0], [1.5]])
    costs = rng.uniform(0.1, 0.3, size=N) * weights.mean()
    relevant = np.zeros(N, dtype=bool)
    relevant[rng.permutation(N)[: max(1, N // 2)]] = True
    payoff = np.stack([set_value(structure, effort, weights[d], relevant) - effort @ costs for d in range(3)])
    live = rnd < rounds
    table = np.where(live[:, None], payoff[demand], 0.0)
    terminal = ~live
    start = np.zeros(S)
    start[rng.integers(3)] = 1.0  # round 0 with a random demand
    obs, num_obs = fully_observed(S, N)
    return finish(f"coalition-{structure}-N{N}-H{rounds}", N, A, sizes,
                  [Factor((), trans_round), Factor((), trans_demand)], [RewardTerm(tuple(range(N)), table)],
                  np.zeros(S), terminal, start, obs, num_obs, gamma, reward_noise=noise,
                  info={"family": "coalition", "structure": structure, "rounds": rounds,
                        "relevant": relevant.tolist()})
