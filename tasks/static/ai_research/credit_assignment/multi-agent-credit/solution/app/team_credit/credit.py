"""Coalition values, Shapley credit, and counterfactual credit of a model's Q(s, ·).

The model represents Q(s, ·) as an additive fallback plus corrections at the
joint actions seen in the data:

    Q(s, b) = c(s) + Σ_i g_i(s, b_i) + Σ_{m seen at s} Δ_m 1[b = b_m].

For the coalition value of C at joint action a under a product policy π,
E_{b~π}[Q(s, (a_C, b_{-C}))] is then an additive term per agent plus, for
each correction, Δ_m Π_{i∈C} 1[b_{m,i} = a_i] Π_{i∉C} π_i(b_{m,i}). All 2^N
coalitions come from outer products of per-agent pairs, as below.
"""

from __future__ import annotations

from math import factorial

import numpy as np


def coalition_table(c: float, g: np.ndarray, seen: np.ndarray, delta: np.ndarray, action: np.ndarray,
                    probs: np.ndarray) -> np.ndarray:
    """All coalition values of one step, flattened.

    Args:
        c: The additive constant c(s).
        g: ``(N, A)`` additive terms g_i(s, ·).
        seen: ``(m, N)`` joint actions with corrections at s.
        delta: ``(m,)`` their corrections Δ.
        action: ``(N,)`` the step's joint action a.
        probs: ``(N, A)`` the policy π_i(· | o_i) at the step.

    Returns:
        ``(2**N,)`` table; bit i of the index (most significant first) is 0
        when agent i keeps a_i and 1 when it redraws. Entry 0 is Q(s, a) and
        the last entry E_{b~π} Q(s, b).
    """
    N = len(action)
    keep = g[np.arange(N), action]
    redraw = (g * probs).sum(1)
    table = np.full(1, c)
    for i in range(N):
        table = (table[:, None] + np.array([keep[i], redraw[i]])[None, :]).reshape(-1)
    if len(delta):
        pairs = np.stack([(seen == action[None, :]).astype(np.float64),
                          probs[np.arange(N)[None, :], seen]], axis=-1)  # (m, N, 2)
        part = delta[:, None]
        for i in range(N):
            part = (part[:, :, None] * pairs[:, i, None, :]).reshape(len(delta), -1)
        table = table + part.sum(0)
    return table


def shapley_weights(num_agents: int) -> np.ndarray:
    """``w[k] = k! (N − k − 1)! / N!`` for coalition sizes k = 0..N − 1."""
    N = num_agents
    return np.array([factorial(k) * factorial(N - k - 1) / factorial(N) for k in range(N)])


def credits(table: np.ndarray, num_agents: int) -> tuple[np.ndarray, np.ndarray]:
    """Shapley and counterfactual credit from a flattened coalition table.

    With v(C) = table[C] − table[nobody keeps], agent i's Shapley credit is
    Σ_{C∌i} w(|C|) (v(C ∪ {i}) − v(C)) and its counterfactual credit is
    v(everyone) − v(everyone but i).

    Returns:
        ``(shapley (N,), counterfactual (N,))``.
    """
    N = num_agents
    index = np.arange(2 ** N)
    bits = (index[:, None] >> (N - 1 - np.arange(N))[None, :]) & 1  # 1 = redraws
    size = N - bits.sum(1)
    w = shapley_weights(N)
    shapley = np.empty(N)
    counterfactual = np.empty(N)
    for i in range(N):
        flag = 1 << (N - 1 - i)
        without = index[bits[:, i] == 1]
        shapley[i] = (table[without - flag] - table[without]) @ w[size[without]]
        counterfactual[i] = table[0] - table[flag]
    return shapley, counterfactual


def marginal_values(c: np.ndarray, g: np.ndarray, pair_state: np.ndarray, pair_actions: np.ndarray,
                    delta: np.ndarray, probs: np.ndarray, agent: int) -> np.ndarray:
    """E_{b_{-i}~π_{-i}} Q(s, (a, b_{-i})) for every state and action of one agent.

    Args:
        c: ``(X,)`` additive constants.
        g: ``(X, N, A)`` additive terms.
        pair_state: ``(P,)`` state of each correction.
        pair_actions: ``(P, N)`` joint action of each correction.
        delta: ``(P,)`` corrections.
        probs: ``(X, N, A)`` policy at every state.
        agent: The agent i.

    Returns:
        ``(X, A)`` values.
    """
    others = [k for k in range(g.shape[1]) if k != agent]
    base = c + sum((g[:, k] * probs[:, k]).sum(1) for k in others) if others else c.copy()
    out = base[:, None] + g[:, agent]
    weight = delta.copy()
    for k in others:
        weight = weight * probs[pair_state, k, pair_actions[:, k]]
    np.add.at(out, (pair_state, pair_actions[:, agent]), weight)
    return out
