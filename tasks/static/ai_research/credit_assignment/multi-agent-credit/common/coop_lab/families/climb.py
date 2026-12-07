"""``climb``: multi-step climbing and penalty games.

The episode has ``stages`` steps. At every stage each pair of agents earns a
payoff from a coordination matrix, scaled by a random stage weight and
averaged so the all-coordinated joint action earns ``N/2`` times the matrix's
best entry. Miscoordination is punished with ``-penalty``.

* ``climbing``: the matrix of Claus and Boutilier, generalized to A actions:
  ``[[11, -p, 0], [-p, 7, 6], [0, 0, 5]]`` plus further actions whose
  diagonal payoff decreases from 4 and whose other entries are 0.
* ``penalty``: ``[[10, 0, -p], [0, 2, 0], [-p, 0, 10]]`` plus further actions
  with diagonal payoff 1.

Every agent observes the stage. Delay comes from the reward delivery mode.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import fully_observed, finish
from coop_lab.game import Factor, RewardTerm, TeamGame


def payoff_matrix(variant: str, num_actions: int, penalty: float) -> np.ndarray:
    """The pairwise coordination matrix ``(A, A)`` of a variant."""
    A = num_actions
    M = np.zeros((A, A))
    if variant == "climbing":
        M[:3, :3] = [[11.0, -penalty, 0.0], [-penalty, 7.0, 6.0], [0.0, 0.0, 5.0]]
        for k in range(3, A):
            M[k, k] = 5.0 - (k - 2)
    elif variant == "penalty":
        M[:3, :3] = [[10.0, 0.0, -penalty], [0.0, 2.0, 0.0], [-penalty, 0.0, 10.0]]
        for k in range(3, A):
            M[k, k] = 1.0
    else:
        raise ValueError(f"unknown climb variant {variant!r}")
    return M


def make_climb(num_agents: int = 2, num_actions: int = 3, penalty: float = 30.0, stages: int = 10,
               variant: str = "climbing", gamma: float = 0.99, seed: int = 0) -> TeamGame:
    """Build a climbing or penalty game.

    Args:
        num_agents: N, 2 to 8.
        num_actions: A, 3 to 5.
        penalty: Miscoordination penalty p, 0 to 100.
        stages: Episode length, at least 1.
        variant: ``"climbing"`` or ``"penalty"``.
        gamma: Discount factor.
        seed: Seed of the stage weights.

    Returns:
        The game. State ``stages`` is terminal.
    """
    if not 2 <= num_agents <= 8 or not 3 <= num_actions <= 5 or stages < 1:
        raise ValueError("climb needs 2-8 agents, 3-5 actions, and at least one stage")
    rng = np.random.default_rng(seed)
    S = stages + 1
    stage = np.arange(S)
    nxt = np.minimum(stage + 1, stages)
    trans = np.zeros((S, 1, S))
    trans[stage, 0, nxt] = 1.0
    weight = rng.uniform(0.5, 1.5, size=S)
    weight[stages] = 0.0
    M = payoff_matrix(variant, num_actions, penalty) / (num_agents - 1)
    pair = weight[:, None] * M.reshape(1, -1)
    rewards = [RewardTerm((i, j), pair.copy()) for i in range(num_agents) for j in range(i + 1, num_agents)]
    terminal = stage == stages
    start = np.zeros(S)
    start[0] = 1.0
    obs, num_obs = fully_observed(S, num_agents)
    return finish(f"climb-{variant}-N{num_agents}-A{num_actions}-H{stages}", num_agents, num_actions, (S,),
                  [Factor((), trans)], rewards, np.zeros(S), terminal, start, obs, num_obs, gamma,
                  info={"family": "climb", "variant": variant, "penalty": penalty, "stages": stages})
