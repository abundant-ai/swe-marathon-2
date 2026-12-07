"""Grid games: ``coupled_grid`` and the noisy-observation grids of ``partial``.

Each agent moves on its own small grid of ``cells`` cells: a line, or a
2×2, 2×3, or 3×3 board when ``layout="board"``. Actions are stay and the
moves (3 on a line, 5 on a board). A move into a cell occupied by one of the
agent's coupling neighbors fails, and with probability ``slip`` any move
fails. Rewards come from joint goal configurations along the coupling graph
(pairwise or k-wise) and a small cost per move. Episodes end with
probability ``1 / horizon`` after every step.

In the noisy variants each agent also carries an observation factor that
copies its next cell with probability ``1 − noise`` and is uniform
otherwise; the agent observes only that factor.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import digits, finish, fully_observed, uniform_start
from coop_lab.game import Factor, RewardTerm, TeamGame

BOARDS = {4: (2, 2), 6: (2, 3), 9: (3, 3)}


def move_table(cells: int, layout: str) -> np.ndarray:
    """``(cells, A)`` target cell of each move; moves off the grid stay put."""
    if layout == "line":
        cell = np.arange(cells)
        return np.stack([cell, np.maximum(cell - 1, 0), np.minimum(cell + 1, cells - 1)], axis=1)
    if layout != "board" or cells not in BOARDS:
        raise ValueError("board layout needs 4, 6, or 9 cells")
    rows, cols = BOARDS[cells]
    r, c = np.divmod(np.arange(cells), cols)
    up, down = np.maximum(r - 1, 0), np.minimum(r + 1, rows - 1)
    left, right = np.maximum(c - 1, 0), np.minimum(c + 1, cols - 1)
    return np.stack([r * cols + c, up * cols + c, down * cols + c, r * cols + left, r * cols + right], axis=1)


def coupling_graph(num_agents: int, degree: int, rng: np.random.Generator) -> list[tuple[int, ...]]:
    """Each agent's coupling neighbors: ``degree`` distinct other agents, drawn at random."""
    if not 0 <= degree <= num_agents - 1:
        raise ValueError("coupling degree must lie in [0, N - 1]")
    return [tuple(sorted(rng.choice([j for j in range(num_agents) if j != i], size=degree, replace=False).tolist()))
            for i in range(num_agents)]


def position_factors(pos: np.ndarray, moves: np.ndarray, neighbors: list[tuple[int, ...]], slip: float,
                     cells: int) -> list[Factor]:
    """One factor per agent: next cell given the joint state and the agent's own action."""
    S, N = pos.shape
    A = moves.shape[1]
    factors = []
    for i in range(N):
        target = moves[pos[:, i]]  # (S, A)
        blocked = np.zeros((S, A), dtype=bool)
        for j in neighbors[i]:
            blocked |= (target == pos[:, j:j + 1]) & (target != pos[:, i:i + 1])
        nxt = np.where(blocked, pos[:, i:i + 1], target)
        table = np.zeros((S, A, cells))
        rows, acts = np.meshgrid(np.arange(S), np.arange(A), indexing="ij")
        np.add.at(table, (rows, acts, nxt), 1.0 - slip)
        np.add.at(table, (rows, acts, np.repeat(pos[:, i:i + 1], A, axis=1)), slip)
        factors.append(Factor((i,), table))
    return factors


def goal_rewards(pos: np.ndarray, neighbors: list[tuple[int, ...]], interaction: str, cells: int,
                 rng: np.random.Generator) -> np.ndarray:
    """``(S,)`` state reward from joint goal configurations along the coupling graph."""
    S, N = pos.shape
    reward = np.zeros(S)
    for i in range(N):
        groups = [(i,)] if not neighbors[i] else (
            [(i, j) for j in neighbors[i]] if interaction == "pairwise" else [(i, *neighbors[i])])
        for group in groups:
            goal = rng.integers(cells, size=len(group))
            bonus = rng.uniform(0.5, 1.5) / len(groups)
            reward += bonus * np.all(pos[:, list(group)] == goal, axis=1)
    return reward


def move_costs(num_agents: int, num_states: int, num_actions: int, cost: float) -> list[RewardTerm]:
    """A cost for every non-stay action of every agent."""
    table = np.full((num_states, num_actions), -cost)
    table[:, 0] = 0.0
    return [RewardTerm((i,), table.copy()) for i in range(num_agents)]


def make_coupled_grid(num_agents: int = 3, cells: int = 4, degree: int = 1, horizon: int = 30,
                      interaction: str = "pairwise", layout: str = "line", slip: float = 0.1, cost: float = 0.05,
                      gamma: float = 0.99, seed: int = 0) -> TeamGame:
    """Build a fully observed coupled grid.

    Args:
        num_agents: N, 2 to 8.
        cells: Cells per agent, 2 to 9.
        degree: Coupling degree, 0 to N - 1.
        horizon: Mean episode length, 20 to 500.
        interaction: ``"pairwise"`` or ``"kwise"`` goal terms.
        layout: ``"line"`` or ``"board"``.
        slip: Probability that a move fails.
        cost: Cost of a move.
        gamma: Discount factor.
        seed: Seed of the graph, goals, and bonuses.

    Returns:
        The game, with ``cells ** N`` joint states.
    """
    if not 2 <= num_agents <= 8 or not 2 <= cells <= 9 or cells ** num_agents > 20000:
        raise ValueError("coupled_grid needs 2-8 agents, 2-9 cells, and at most 20,000 joint states")
    if num_agents >= 7 and cells ** num_agents > 6561:
        raise ValueError("games with 7 or 8 agents have at most 6,561 joint states")
    rng = np.random.default_rng(seed)
    moves = move_table(cells, layout)
    sizes = (cells,) * num_agents
    pos = digits(sizes)
    S = len(pos)
    neighbors = coupling_graph(num_agents, degree, rng)
    factors = position_factors(pos, moves, neighbors, slip, cells)
    rewards = [RewardTerm((), goal_rewards(pos, neighbors, interaction, cells, rng)[:, None]),
               *move_costs(num_agents, S, moves.shape[1], cost)]
    obs, num_obs = fully_observed(S, num_agents)
    return finish(f"coupled_grid-N{num_agents}-C{cells}-k{degree}", num_agents, moves.shape[1], sizes, factors,
                  rewards, np.full(S, 1.0 / horizon), np.zeros(S, dtype=bool), uniform_start(np.ones(S, bool)), obs,
                  num_obs, gamma, info={"family": "coupled_grid", "neighbors": neighbors, "horizon": horizon})


def make_noisy_grid(num_agents: int = 2, cells: int = 4, noise: float = 0.2, task: str = "meeting",
                    degree: int = 1, horizon: int = 20, layout: str = "line", cost: float = 0.05,
                    gamma: float = 0.95, seed: int = 0) -> TeamGame:
    """Build a grid in which each agent observes only a noisy copy of its own cell.

    Args:
        num_agents: N, 2 to 4.
        cells: Cells per agent; the game has ``cells ** (2N)`` joint states.
        noise: Probability σ that an observation is uniform instead of exact, 0 to 0.4.
        task: ``"meeting"`` (reward 1 whenever all agents share a cell) or
            ``"goals"`` (pairwise goal configurations, as in ``coupled_grid``).
        degree: Coupling degree for blocking and goals.
        horizon: Mean episode length.
        layout: ``"line"`` or ``"board"``.
        cost: Cost of a move.
        gamma: Discount factor.
        seed: Seed.

    Returns:
        The game. Moves are deterministic so that the observation is a noisy
        copy of the realized cell.
    """
    if not 2 <= num_agents <= 4 or cells ** (2 * num_agents) > 20000 or not 0 <= noise <= 0.4:
        raise ValueError("noisy grids need 2-4 agents, noise in [0, 0.4], and at most 20,000 joint states")
    rng = np.random.default_rng(seed)
    moves = move_table(cells, layout)
    N, A = num_agents, moves.shape[1]
    sizes = (cells,) * (2 * N)
    z = digits(sizes)
    pos = z[:, :N]
    S = len(z)
    neighbors = coupling_graph(N, degree, rng)
    position = position_factors(pos, moves, neighbors, 0.0, cells)
    observe = []
    for factor in position:
        observe.append(Factor(factor.scope, (1.0 - noise) * factor.table + noise / cells))
    if task == "meeting":
        state_reward = np.all(pos == pos[:, :1], axis=1).astype(np.float64)
    elif task == "goals":
        state_reward = goal_rewards(pos, neighbors, "pairwise", cells, rng)
    else:
        raise ValueError(f"unknown noisy grid task {task!r}")
    rewards = [RewardTerm((), state_reward[:, None]), *move_costs(N, S, A, cost)]
    start = np.all(z[:, N:] == pos, axis=1).astype(np.float64)
    start /= start.sum()
    return finish(f"partial-{task}-N{N}-C{cells}-s{noise:.2f}", N, A, sizes, [*position, *observe], rewards,
                  np.full(S, 1.0 / horizon), np.zeros(S, dtype=bool), start, z[:, N:], cells, gamma,
                  info={"family": "partial", "variant": task, "noise": noise, "neighbors": neighbors})
