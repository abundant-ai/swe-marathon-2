"""Exact solvers: V^π, Q^π, Q*, the optimal team return, and exact credit.

All quantities are computed in float64 from the game tables. Policy
evaluation and value iteration run on the GPU when PyTorch sees one and on
the CPU otherwise (see :mod:`coop_lab.backend`); pass ``device="cpu"`` to
force NumPy. Small games (at most ``DENSE_LIMIT`` joint states) are solved
with a dense linear system instead of iteration.

Credit follows the definitions in the package README. For a step with joint
state ``s`` and joint action ``a``, the coalition value of a set ``C`` of
agents is ``v(C) = E_{b~π}[Q^π(s, (a_C, b_{-C}))] − V^π(s)``. All ``2^N``
coalition values come from one contraction of ``Q^π(s, ·)`` with, for each
agent, the two rows ``[e_{a_i}, π_i(· | o_i)]``; Shapley and counterfactual
credit follow from that table.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import factorial

import numpy as np

from coop_lab.backend import Backend, select
from coop_lab.game import TeamGame

DENSE_LIMIT = 3000
AGENT_LETTERS = "abcdefghijkl"
FACTOR_LETTERS = "ABCDEFGHIJKLMNOPQRTUVWXYZ"  # no S: the batch letter is "s"
BIT_LETTERS = "ABCDEFGHIJKL"


def policy_probs(game: TeamGame, table: np.ndarray) -> np.ndarray:
    """Per-state action distributions of a decentralized policy.

    Args:
        game: The game; its ``observations`` map each state to observation ids.
        table: ``(N, O, A)`` policy table, ``table[i, o]`` = π_i(· | o).

    Returns:
        ``(S, N, A)`` array with ``out[s, i] = table[i, obs_i(s)]``.
    """
    agents = np.arange(game.num_agents)
    return table[agents[None, :], game.observations]


def _scope_probs(probs: np.ndarray, scope: tuple[int, ...]) -> np.ndarray:
    """``(n, A**k)`` joint probability of each scope action, agent order as in the scope."""
    out = np.ones((probs.shape[0], 1))
    for agent in scope:
        out = (out[:, :, None] * probs[:, agent, None, :]).reshape(probs.shape[0], -1)
    return out


def expected_reward(game: TeamGame, probs: np.ndarray) -> np.ndarray:
    """r^π(s) = E_{a~π(·|s)} r(s, a) for every state, shape ``(S,)``."""
    out = np.zeros(game.num_states)
    for term in game.rewards:
        out += np.einsum("sj,sj->s", term.table, _scope_probs(probs, term.scope))
    return out


def _transition_operands(game: TeamGame, rows: np.ndarray) -> tuple[list[str], list[np.ndarray], str]:
    """Einsum terms for the factor tables at ``rows``: subscripts, arrays, and agent letters used."""
    A = game.num_actions
    subs, arrays, used = [], [], set()
    for m, factor in enumerate(game.factors):
        letters = "".join(AGENT_LETTERS[i] for i in factor.scope)
        used.update(factor.scope)
        table = factor.table[rows].reshape((len(rows),) + (A,) * len(factor.scope) + (game.factor_sizes[m],))
        subs.append("s" + letters + FACTOR_LETTERS[m])
        arrays.append(table)
    return subs, arrays, "".join(AGENT_LETTERS[i] for i in sorted(used))


def _chunks(total: int, size: int) -> list[np.ndarray]:
    """Consecutive index blocks of at most ``size`` covering ``range(total)``."""
    return [np.arange(start, min(start + size, total)) for start in range(0, total, size)]


def _expected_next(game: TeamGame, probs: np.ndarray, V: np.ndarray, backend: Backend, chunk: int) -> np.ndarray:
    """E_{a~π} Σ_{s'} P(s'|s,a) V(s') for every state, as a NumPy array ``(S,)``."""
    out = np.empty(game.num_states)
    v_letters = "".join(FACTOR_LETTERS[m] for m in range(len(game.factor_sizes)))
    v_tensor = backend.asarray(V.reshape(game.factor_sizes))
    for rows in _chunks(game.num_states, chunk):
        subs, arrays, agents = _transition_operands(game, rows)
        for letter in agents:
            subs.append("s" + letter)
            arrays.append(probs[rows, AGENT_LETTERS.index(letter)])
        expr = ",".join(subs + [v_letters]) + "->s"
        out[rows] = backend.to_numpy(backend.einsum(expr, *[backend.asarray(x) for x in arrays], v_tensor))
    return out


def _dense_transition(game: TeamGame, probs: np.ndarray) -> np.ndarray:
    """``(S, S)`` matrix P^π(s' | s) for small games."""
    subs, arrays, agents = _transition_operands(game, np.arange(game.num_states))
    for letter in agents:
        subs.append("s" + letter)
        arrays.append(probs[:, AGENT_LETTERS.index(letter)])
    out = "s" + "".join(FACTOR_LETTERS[m] for m in range(len(game.factor_sizes)))
    return np.einsum(",".join(subs) + "->" + out, *arrays, optimize="greedy").reshape(game.num_states, -1)


@dataclass(frozen=True)
class SolverSettings:
    """Convergence settings of the iterative solvers.

    Attributes:
        tol: Stop when the largest change is below ``tol · max(1, max |V|)``.
        max_iter: Iteration cap; exceeding it raises ``RuntimeError``.
        chunk: States per einsum block, to bound memory.
        device: Backend device (see :func:`coop_lab.backend.select`).
    """

    tol: float = 1e-11
    max_iter: int = 200_000
    chunk: int = 512
    device: str | None = None


def evaluate_policy(game: TeamGame, probs: np.ndarray, settings: SolverSettings = SolverSettings()) -> np.ndarray:
    """Exact V^π for a decentralized policy.

    Args:
        game: The game.
        probs: ``(S, N, A)`` per-state agent distributions, e.g. from :func:`policy_probs`.
        settings: Iteration settings; small games use a dense solve instead.

    Returns:
        ``(S,)`` float64 V^π, zero on terminal states.

    Raises:
        RuntimeError: Iteration did not converge within ``settings.max_iter``.
    """
    r_pi = expected_reward(game, probs)
    live = ~game.terminal
    cont = game.gamma * (1.0 - game.end_prob)
    if game.num_states <= DENSE_LIMIT:
        P = _dense_transition(game, probs) * cont[:, None]
        P[:, game.terminal] = 0.0
        system = np.eye(game.num_states) - P
        system[game.terminal] = 0.0
        system[game.terminal, game.terminal] = 1.0
        rhs = np.where(live, r_pi, 0.0)
        return np.linalg.solve(system, rhs)
    backend = select(settings.device)
    V = np.zeros(game.num_states)
    for _ in range(settings.max_iter):
        new = np.where(live, r_pi + cont * _expected_next(game, probs, V, backend, settings.chunk), 0.0)
        change = np.max(np.abs(new - V))
        V = new
        if change <= settings.tol * max(1.0, np.max(np.abs(V))):
            return V
    raise RuntimeError(f"policy evaluation did not converge in {settings.max_iter} iterations")


def _broadcast(array: np.ndarray, agents: tuple[int, ...], num_agents: int, lead: int) -> np.ndarray:
    """Insert unit axes so an array over sorted ``agents`` axes broadcasts against all N agent axes."""
    if list(agents) != sorted(agents):
        raise ValueError("agent axes must be in increasing order")
    present = set(agents)
    shape = list(array.shape[:lead]) + [array.shape[lead + list(agents).index(j)] if j in present else 1
                                         for j in range(num_agents)]
    return array.reshape(shape)


def q_tensors(game: TeamGame, V: np.ndarray, states: np.ndarray) -> np.ndarray:
    """Q(s, ·) over every joint action for a batch of states.

    Args:
        game: The game.
        V: ``(S,)`` state values (V^π for Q^π, V* for Q*).
        states: ``(n,)`` joint-state indices.

    Returns:
        ``(n,) + (A,) * N`` array; entry ``[k, a_1, ..., a_N]`` is Q(states[k], a).
    """
    states = np.asarray(states, dtype=np.int64)
    N, A = game.num_agents, game.num_actions
    out = np.zeros((len(states),) + (A,) * N)
    for term in game.rewards:
        table = term.table[states].reshape((len(states),) + (A,) * len(term.scope))
        out += _broadcast(table, term.scope, N, 1)
    subs, arrays, agents = _transition_operands(game, states)
    v_letters = "".join(FACTOR_LETTERS[m] for m in range(len(game.factor_sizes)))
    ev = np.einsum(",".join(subs + [v_letters]) + "->s" + agents, *arrays, V.reshape(game.factor_sizes),
                   optimize="greedy")
    scope = tuple(AGENT_LETTERS.index(c) for c in agents)
    cont = game.gamma * (1.0 - game.end_prob[states])
    out += cont.reshape((-1,) + (1,) * N) * _broadcast(ev, scope, N, 1)
    return out


def optimal_values(game: TeamGame, settings: SolverSettings = SolverSettings()) -> np.ndarray:
    """V* of the centralized team problem, by value iteration over joint actions.

    In fully observed games every agent sees the joint state, so a
    deterministic decentralized policy attains V*; in partially observed
    games V* is an upper bound on any decentralized policy's value.

    Returns:
        ``(S,)`` float64, zero on terminal states.

    Raises:
        RuntimeError: Iteration did not converge.
    """
    live = ~game.terminal
    V = np.zeros(game.num_states)
    chunk = max(1, min(settings.chunk, (1 << 22) // game.num_joint_actions))
    for _ in range(settings.max_iter):
        new = np.zeros_like(V)
        for rows in _chunks(game.num_states, chunk):
            q = q_tensors(game, V, rows).reshape(len(rows), -1)
            new[rows] = q.max(axis=1)
        new = np.where(live, new, 0.0)
        change = np.max(np.abs(new - V))
        V = new
        if change <= settings.tol * max(1.0, np.max(np.abs(V))):
            return V
    raise RuntimeError("value iteration did not converge")


def start_value(game: TeamGame, V: np.ndarray) -> float:
    """Expected value at the start distribution, Σ_s start(s) V(s)."""
    return float(game.start @ V)


def coalition_values(q: np.ndarray, actions: np.ndarray, probs: np.ndarray) -> np.ndarray:
    """All coalition values for a batch of steps.

    Args:
        q: ``(n,) + (A,) * N`` values Q(s_k, ·).
        actions: ``(n, N)`` joint actions a_k.
        probs: ``(n, N, A)`` target distributions π_i(· | o_{i,k}).

    Returns:
        ``(n,) + (2,) * N`` array. Along each agent axis, index 0 means the
        agent keeps its action (it is in the coalition) and index 1 means it
        redraws from its policy. Entry ``[k, 1, ..., 1]`` is V^π(s_k); the
        caller subtracts it to obtain v(C).
    """
    n, N, A = probs.shape
    rows = np.zeros((n, N, 2, A))
    rows[np.arange(n)[:, None], np.arange(N)[None, :], 0, actions] = 1.0
    rows[:, :, 1, :] = probs
    subs = ["n" + AGENT_LETTERS[:N]] + ["n" + BIT_LETTERS[i] + AGENT_LETTERS[i] for i in range(N)]
    expr = ",".join(subs) + "->n" + BIT_LETTERS[:N]
    return np.einsum(expr, q, *[rows[:, i] for i in range(N)], optimize="greedy")


def shapley_weights(num_agents: int) -> np.ndarray:
    """``w[c] = c! (N − c − 1)! / N!`` for coalition sizes ``c = 0..N−1``."""
    N = num_agents
    return np.array([factorial(c) * factorial(N - c - 1) / factorial(N) for c in range(N)])


def credit_from_coalitions(table: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Shapley credit, counterfactual credit, and advantage from coalition tables.

    Args:
        table: ``(n,) + (2,) * N`` output of :func:`coalition_values`.

    Returns:
        ``(shapley (n, N), counterfactual (n, N), advantage (n,))``.
    """
    n, N = table.shape[0], table.ndim - 1
    flat = table.reshape(n, -1)
    bits = np.array(np.unravel_index(np.arange(2 ** N), (2,) * N)).T  # 1 = redraws
    size = (bits == 0).sum(axis=1)  # coalition size
    weights = shapley_weights(N)
    full = flat[:, 0]
    base = flat[:, -1]
    shapley = np.zeros((n, N))
    counterfactual = np.zeros((n, N))
    for i in range(N):
        without = np.where(bits[:, i] == 1)[0]  # coalitions not containing i
        with_i = without - (1 << (N - 1 - i))
        w = weights[size[without]]
        shapley[:, i] = (flat[:, with_i] - flat[:, without]) @ w
        counterfactual[:, i] = full - flat[:, 1 << (N - 1 - i)]  # everyone but i keeps its action
    return shapley, counterfactual, full - base


@dataclass(frozen=True)
class StepTruth:
    """Exact quantities at a batch of steps.

    Attributes:
        values: ``(n,)`` V^π(s_k).
        advantage: ``(n,)`` A^π(s_k, a_k).
        shapley: ``(n, N)`` φ_i(s_k, a_k).
        counterfactual: ``(n, N)`` κ_i(s_k, a_k).
    """

    values: np.ndarray
    advantage: np.ndarray
    shapley: np.ndarray
    counterfactual: np.ndarray


def step_truth(game: TeamGame, V: np.ndarray, probs: np.ndarray, states: np.ndarray, actions: np.ndarray,
               chunk: int | None = None) -> StepTruth:
    """Exact values and both credits at the given steps.

    Args:
        game: The game.
        V: ``(S,)`` V^π of the target policy.
        probs: ``(S, N, A)`` target policy per state.
        states: ``(n,)`` joint-state indices.
        actions: ``(n, N)`` joint actions, any actions allowed.
        chunk: Steps per block; by default sized to keep blocks near 32 MB.

    Returns:
        The exact quantities, row by row.
    """
    states = np.asarray(states, dtype=np.int64)
    actions = np.asarray(actions, dtype=np.int64)
    n = len(states)
    if chunk is None:
        chunk = max(1, (1 << 22) // game.num_joint_actions)
    parts = []
    for rows in _chunks(n, chunk):
        unique, inverse = np.unique(states[rows], return_inverse=True)
        q = q_tensors(game, V, unique)[inverse]
        parts.append(coalition_values(q, actions[rows], probs[states[rows]]))
    table = np.concatenate(parts) if parts else np.zeros((0,) + (2,) * game.num_agents)
    shapley, counterfactual, advantage = credit_from_coalitions(table)
    return StepTruth(values=V[states], advantage=advantage, shapley=shapley, counterfactual=counterfactual)


def relative_credit_error(estimate: np.ndarray, truth: np.ndarray, floor: float = 1e-12) -> float:
    """Σ (ĉ − c)² / Σ c² over all steps and agents; ``inf`` for non-finite estimates."""
    estimate = np.asarray(estimate, dtype=np.float64)
    if estimate.shape != truth.shape or not np.all(np.isfinite(estimate)):
        return float("inf")
    return float(np.sum((estimate - truth) ** 2) / max(np.sum(truth ** 2), floor))


def relative_value_error(estimate: np.ndarray, truth: np.ndarray, floor: float = 1e-12) -> float:
    """‖V̂ − V‖ / ‖V‖ over the given steps; ``inf`` for non-finite estimates."""
    estimate = np.asarray(estimate, dtype=np.float64)
    if estimate.shape != truth.shape or not np.all(np.isfinite(estimate)):
        return float("inf")
    return float(np.sqrt(np.sum((estimate - truth) ** 2) / max(np.sum(truth ** 2), floor)))
