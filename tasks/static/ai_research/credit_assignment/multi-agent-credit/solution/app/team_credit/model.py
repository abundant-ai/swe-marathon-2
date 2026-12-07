"""The empirical model: visited (state, joint action) pairs, rewards, and next-state weights.

For every pair p = (x, b) seen in the data, with n_p visits:

* r_p is the per-step reward recovered from the delivered rewards;
* G_p is the row Σ_{t ∈ p} γ_t e_{x_{t+1}} / n_p, so that
  r_p + G_p V estimates Q(x, b) = r(x, b) + E[γ_t V(x')], with termination
  folded into γ_t = 0.

Pairs are sorted by (state, joint action), so the pairs of state x are the
slice ``indptr[x]:indptr[x + 1]``.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp

from team_credit.buffers import Flat
from team_credit.delivery import Hypothesis, candidate_rules, fit_rewards
from team_credit.indexing import decode_joint

LSQR_ITERATIONS = 400
LSQR_DAMP = 1e-6
PAIR_SCALE = 0.3


@dataclass(frozen=True)
class Model:
    """An empirical model over visited pairs.

    Attributes:
        num_states: X, the number of state ids.
        keys: ``(P,)`` sorted pair keys x · J + joint code.
        pair_state: ``(P,)`` state id of each pair.
        pair_actions: ``(P, N)`` joint action of each pair.
        counts: ``(P,)`` visits.
        rewards: ``(P,)`` recovered per-step rewards.
        next_weights: ``(P, X)`` sparse G.
        indptr: ``(X + 1,)`` pair slice of each state.
        start: ``(X,)`` empirical start distribution.
        visits: ``(X,)`` visits of each state as s_t.
        rule: The delivery rule used.
    """

    num_states: int
    keys: np.ndarray
    pair_state: np.ndarray
    pair_actions: np.ndarray
    counts: np.ndarray
    rewards: np.ndarray
    next_weights: sp.csr_matrix
    indptr: np.ndarray
    start: np.ndarray
    visits: np.ndarray
    rule: Hypothesis


def reward_basis(flat: Flat, pair: np.ndarray, num_pairs: int, num_states: int, num_agents: int,
                 num_actions: int) -> sp.csr_matrix:
    """Per-step reward basis: c(x) + Σ_i g_i(x, b_i) + PAIR_SCALE · z_p, one row per step."""
    n = len(pair)
    actions = decode_joint(flat.joint, num_agents, num_actions)
    cols = [flat.state] + [num_states + (flat.state * num_agents + i) * num_actions + actions[:, i]
                           for i in range(num_agents)]
    width = num_states * (1 + num_agents * num_actions)
    cols.append(width + pair)
    data = np.concatenate([np.ones(n * (num_agents + 1)), np.full(n, PAIR_SCALE)])
    rows = np.tile(np.arange(n), num_agents + 2)
    return sp.csr_matrix((data, (rows, np.concatenate(cols))), shape=(n, width + num_pairs))


def recover_rewards(flat: Flat, pair: np.ndarray, num_pairs: int, num_states: int, num_agents: int,
                    num_actions: int, gamma: float) -> tuple[np.ndarray, Hypothesis]:
    """Per-pair rewards from delivered rewards, choosing the delivery rule with the smallest residual.

    Immediate delivery gives each pair's mean reward. Otherwise per-step rewards are written as an
    additive part plus a scaled per-pair part and fitted by least squares; where the delivered sums
    leave rewards undetermined, the minimum-norm solution puts as much as it can in the additive part.

    Returns:
        ``(rewards (P,), rule)``.
    """
    ends = np.cumsum(flat.lengths) - 1
    position = np.arange(len(pair)) - np.repeat(ends - flat.lengths + 1, flat.lengths)
    last = np.zeros(len(pair), dtype=bool)
    last[ends] = True
    early = np.unique(position[(flat.delivered != 0.0) & ~last])
    rules = candidate_rules(early, bool(np.any(flat.delivered != 0.0)))
    if rules == [Hypothesis("immediate")]:
        total = np.bincount(pair, weights=flat.delivered, minlength=num_pairs)
        return total / np.maximum(np.bincount(pair, minlength=num_pairs), 1), rules[0]
    basis = reward_basis(flat, pair, num_pairs, num_states, num_agents, num_actions)
    first = np.unique(pair, return_index=True)[1]
    best: tuple[float, np.ndarray, Hypothesis] | None = None
    for rule in rules:
        weights, residual = fit_rewards(flat.lengths, basis, flat.delivered, gamma, rule, LSQR_ITERATIONS,
                                        LSQR_DAMP)
        per_pair = np.zeros(num_pairs)
        per_pair[pair[first]] = (basis[first] @ weights)
        if best is None or residual < best[0] - 1e-12:
            best = (residual, per_pair, rule)
    assert best is not None
    return best[1], best[2]


def fit_model(flat: Flat, num_states: int, num_agents: int, num_actions: int, gamma: float) -> Model:
    """Fit the empirical model to all stored steps.

    Args:
        flat: The stored steps.
        num_states: X, the number of state ids so far.
        num_agents: N.
        num_actions: A.
        gamma: Discount factor.

    Returns:
        The model.
    """
    J = num_actions ** num_agents
    keys, pair, counts = np.unique(flat.state * J + flat.joint, return_inverse=True, return_counts=True)
    P = len(keys)
    rewards, rule = recover_rewards(flat, pair, P, num_states, num_agents, num_actions, gamma)
    G = sp.csr_matrix((flat.discount / counts[pair], (pair, flat.next_state)), shape=(P, num_states))
    G.sum_duplicates()
    pair_state = keys // J
    start = np.bincount(flat.start, minlength=num_states).astype(np.float64)
    return Model(num_states=num_states, keys=keys, pair_state=pair_state,
                 pair_actions=decode_joint(keys % J, num_agents, num_actions), counts=counts.astype(np.float64),
                 rewards=rewards, next_weights=G,
                 indptr=np.searchsorted(pair_state, np.arange(num_states + 1)),
                 start=start / max(start.sum(), 1.0),
                 visits=np.bincount(flat.state, minlength=num_states).astype(np.float64), rule=rule)


def pair_probs(model: Model, probs: np.ndarray) -> np.ndarray:
    """π(b_p | x_p) of every pair under per-state product policies ``probs (X, N, A)``."""
    N = model.pair_actions.shape[1]
    out = np.ones(len(model.keys))
    for i in range(N):
        out *= probs[model.pair_state, i, model.pair_actions[:, i]]
    return out
