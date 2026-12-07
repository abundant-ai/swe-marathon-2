"""``random_game``: random sparse cooperative games with k-local coupling.

Each agent owns one state factor with ``values`` values, so the game has
``values ** N`` joint states. Factor i moves according to the joint state and
the actions of a scope of ``coupling`` agents: agent i and ``coupling − 1``
others. For every state and scope action the factor stays put with a high,
random probability (long mixing times) and otherwise jumps to one random
value. Reward term i has the same scope; about a fifth of its entries are
non-zero, drawn from a standard normal. Episodes end with probability
``1 / horizon`` after every step.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import digits, finish, fully_observed, uniform_start
from coop_lab.game import Factor, RewardTerm, TeamGame

TABLE_LIMIT = 30_000_000  # entries over all factor tables, to bound memory


def make_random_game(num_agents: int = 3, values: int = 4, num_actions: int = 2, coupling: int = 2,
                     horizon: int = 50, stickiness: tuple[float, float] = (0.7, 0.95), density: float = 0.2,
                     gamma: float = 0.99, seed: int = 0) -> TeamGame:
    """Build a random game.

    Args:
        num_agents: N, 2 to 6.
        values: Values per factor; the game has ``values ** N`` states (50 to 20,000).
        num_actions: A, 2 to 4.
        coupling: Scope size k of every factor and reward term, 1 to N.
        horizon: Mean episode length.
        stickiness: Range of the probability that a factor keeps its value.
        density: Fraction of non-zero reward entries.
        gamma: Discount factor.
        seed: Seed.

    Returns:
        The game.

    Raises:
        ValueError: Parameters out of range, or tables above ``TABLE_LIMIT`` entries.
    """
    N, A, k = num_agents, num_actions, coupling
    S = values ** N
    if not 2 <= N <= 6 or not 2 <= A <= 4 or not 1 <= k <= N or not 50 <= S <= 20000 or values < 2:
        raise ValueError("random_game needs 2-6 agents, 2-4 actions, coupling in [1, N], and 50-20,000 states")
    if N * S * A ** k * (values + 1) > TABLE_LIMIT:
        raise ValueError("tables too large; lower the coupling or the number of states")
    rng = np.random.default_rng(seed)
    sizes = (values,) * N
    z = digits(sizes)
    J = A ** k
    factors, rewards = [], []
    for i in range(N):
        others = rng.choice([j for j in range(N) if j != i], size=k - 1, replace=False)
        scope = tuple(sorted([i, *others.tolist()]))
        stay = rng.uniform(*stickiness, size=(S, J))
        jump = rng.integers(values, size=(S, J))
        table = np.zeros((S, J, values))
        rows, cols = np.meshgrid(np.arange(S), np.arange(J), indexing="ij")
        np.add.at(table, (rows, cols, np.repeat(z[:, i:i + 1], J, axis=1)), stay)
        np.add.at(table, (rows, cols, jump), 1.0 - stay)
        factors.append(Factor(scope, table))
        reward = rng.standard_normal((S, J)) * (rng.random((S, J)) < density)
        rewards.append(RewardTerm(scope, reward))
    obs, num_obs = fully_observed(S, N)
    return finish(f"random_game-N{N}-S{S}-A{A}-k{k}", N, A, sizes, factors, rewards, np.full(S, 1.0 / horizon),
                  np.zeros(S, dtype=bool), uniform_start(np.ones(S, bool)), obs, num_obs, gamma,
                  info={"family": "random_game", "coupling": k, "horizon": horizon})
