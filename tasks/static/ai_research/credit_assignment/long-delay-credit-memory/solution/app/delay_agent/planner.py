"""Backward value computation: the second half of the credit-assignment rule.

Given the aggregated transitions and the pooled reward estimates, the action
value of an information state ``s`` is the empirical Bellman backup

    Q(s, a) = sum_{s'} P(s' | s, a) * (r(s, a, ends(s')) + V(s')),   V(terminal) = 0,
    V(s) = max over tried actions a of Q(s, a),

with undiscounted returns. Each transition moves to a state with more events,
or with the same events and one more elapsed step, so the states are ordered
by ``(event count, elapsed steps)`` and one backward pass over that order
computes every value exactly. The pass takes one sweep regardless of the
delay: a payoff 2,000 steps after a decision reaches the decision in a single
computation, without bootstrapping through intermediate estimates.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from delay_agent.memory import TAU_BITS, EventTrie, decode
from delay_agent.rewards import CellStats, pooled_means
from delay_agent.store import TransitionStore


@dataclass
class Model:
    """A solved model.

    Attributes:
        keys: State keys by state id.
        sorted_keys, sorted_ids: ``keys`` sorted, for lookup.
        q: ``(num_states, A)`` action values, NaN for untried actions.
        q_explore: Optimistic action values used while training: at event
            states, actions tried fewer than ``optimism_visits`` times are
            valued above every known value, and the optimism propagates back
            through the same backward pass. ``None`` for a final model.
        counts: ``(num_states, A)`` visit counts.
        greedy: Greedy action of each state.
        default_action: Fallback action for each symbol, -1 if unseen.
    """

    keys: np.ndarray
    sorted_keys: np.ndarray
    sorted_ids: np.ndarray
    q: np.ndarray
    q_explore: np.ndarray | None
    counts: np.ndarray
    greedy: np.ndarray
    default_action: np.ndarray

    def lookup(self, keys: np.ndarray) -> np.ndarray:
        """State ids of ``keys``; -1 for unknown keys."""
        out = np.full(len(keys), -1, np.int64)
        if not len(self.sorted_keys):
            return out
        pos = np.minimum(np.searchsorted(self.sorted_keys, keys), len(self.sorted_keys) - 1)
        hit = (self.sorted_keys[pos] == keys) & (keys >= 0)
        out[hit] = self.sorted_ids[pos[hit]]
        return out


def continue_run(model: Model, ids: np.ndarray, prev_actions: np.ndarray) -> np.ndarray:
    """Whether an ordinary step should repeat the previous action: the state is unknown or that action untried."""
    keep = ids < 0
    known = ~keep
    keep[known] = model.counts[ids[known], prev_actions[known]] <= 0
    return keep


def greedy_actions(q: np.ndarray, counts: np.ndarray, tolerance: float) -> np.ndarray:
    """Deterministic greedy choice: highest value, then most visits, then lowest index, among tied values."""
    filled = np.where(np.isnan(q), -np.inf, q)
    best = filled.max(axis=1, keepdims=True)
    tied = filled >= best - tolerance * (1.0 + np.abs(best))
    score = np.where(tied, counts, -1.0)
    return np.argmax(score, axis=1).astype(np.int64)


def solve(store: TransitionStore, trie: EventTrie, max_events: int, num_symbols: int,
          z_thresholds: tuple[float, ...], min_count: int, prior_weight: float, tolerance: float,
          optimism_visits: int = 0) -> Model:
    """Pool rewards, run the backward pass, and return the solved model.

    With ``optimism_visits`` > 0, also computes the optimistic values used for
    exploration (``Model.q_explore``).
    """
    depths_of_nodes = np.asarray(trie.depth, np.int64)
    s, a, nxt, count, total, squares = store.table()
    num_actions = store.num_actions
    keys = store.states.keys.copy()
    num_states = len(keys)
    node, symbol, tau = decode(keys)

    ends = (nxt < 0).astype(np.int64)
    cell_code = (s * num_actions + a) * 2 + ends
    cells, cell_of_entry = np.unique(cell_code, return_inverse=True)
    cell_of_entry = cell_of_entry.reshape(-1)
    c_sa, c_end = np.divmod(cells, 2)
    c_s, c_a = np.divmod(c_sa, num_actions)
    m = len(cells)
    stats = CellStats(c_s, node[c_s], symbol[c_s], c_a, c_end, tau[c_s], trie.ancestors(node[c_s], max_events),
                      np.bincount(cell_of_entry, weights=count, minlength=m),
                      np.bincount(cell_of_entry, weights=total, minlength=m),
                      np.bincount(cell_of_entry, weights=squares, minlength=m))
    reward = pooled_means(stats, z_thresholds, min_count, prior_weight)[cell_of_entry]

    order = depths_of_nodes[node] << TAU_BITS | tau
    entry_order = order[s]
    sort = np.argsort(-entry_order, kind="stable")
    s, a, nxt, count, reward, entry_order = s[sort], a[sort], nxt[sort], count[sort], reward[sort], entry_order[sort]
    sa = s * num_actions + a
    n_sa = np.bincount(sa, weights=count, minlength=num_states * num_actions)
    bounds = np.flatnonzero(np.diff(entry_order)) + 1
    groups = (np.concatenate([[0], bounds]), np.concatenate([bounds, [len(s)]]))
    q_sum = _backward(s, sa, nxt, count, reward, n_sa, groups, num_states, num_actions, None)
    counts = n_sa.reshape(num_states, num_actions)
    q = np.where(counts > 0, q_sum.reshape(num_states, num_actions) / np.maximum(counts, 1), np.nan)
    q_explore = None
    if optimism_visits > 0 and num_states:
        finite = q[np.isfinite(q)]
        high = float(finite.max()) + max(1.0, float(finite.max() - finite.min()))
        optimistic = (store.event[:num_states, None] & (counts < optimism_visits)).reshape(-1)
        q_opt = _backward(s, sa, nxt, count, reward, n_sa, groups, num_states, num_actions, (optimistic, high))
        q_explore = np.where(counts > 0, q_opt.reshape(num_states, num_actions) / np.maximum(counts, 1), np.nan)
        q_explore = np.where(optimistic.reshape(num_states, num_actions), high, q_explore).astype(np.float32)
    greedy = greedy_actions(q, counts, tolerance) if num_states else np.zeros(0, np.int64)

    default = np.full(num_symbols, -1, np.int64)
    if num_states:
        visits = counts.sum(axis=1)
        votes = np.zeros((num_symbols, num_actions))
        np.add.at(votes, (symbol, greedy), visits)
        seen = votes.sum(axis=1) > 0
        default[seen] = votes[seen].argmax(axis=1)
    order_keys = np.argsort(keys, kind="stable")
    return Model(keys, keys[order_keys], order_keys.astype(np.int64), q.astype(np.float32), q_explore, counts,
                 greedy, default)


def _backward(s: np.ndarray, sa: np.ndarray, nxt: np.ndarray, count: np.ndarray, reward: np.ndarray,
              n_sa: np.ndarray, groups: tuple[np.ndarray, np.ndarray], num_states: int, num_actions: int,
              optimism: tuple[np.ndarray, float] | None) -> np.ndarray:
    """One backward pass; returns count-weighted action-value sums per ``(state, action)``.

    Args:
        optimism: ``(mask over state-action pairs, value)``: pairs in the mask
            are valued at ``value`` when taking the maximum, or ``None``.
    """
    q_sum = np.zeros(num_states * num_actions)
    value = np.zeros(num_states + 1)  # value[-1] is the terminal value 0
    immediate = count * reward
    for lo, hi in zip(*groups):
        np.add.at(q_sum, sa[lo:hi], immediate[lo:hi] + count[lo:hi] * value[nxt[lo:hi]])
        states = np.unique(s[lo:hi])
        rows = states[:, None] * num_actions + np.arange(num_actions)
        n = n_sa[rows]
        q = np.where(n > 0, q_sum[rows] / np.maximum(n, 1), -np.inf)
        if optimism is not None:
            q = np.where(optimism[0][rows], optimism[1], q)
        value[states] = q.max(axis=1)
    return q_sum
