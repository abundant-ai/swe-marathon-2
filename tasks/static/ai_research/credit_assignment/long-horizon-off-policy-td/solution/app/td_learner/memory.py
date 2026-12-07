"""Adaptive memory: grow a context of past distinct packets only where it changes what follows.

Each step's history is summarized by the packets of its last ``MAX_DEPTH`` runs (a run is a
stretch of equal consecutive packets). A depth-d context is extended by one run when its
extensions by one to ``LOOK`` runs differ in either of two ways, tested within the context:

- what follows: the action together with the packets of the next h runs, for each h in
  ``HORIZONS``, compared by a likelihood-ratio statistic G against the penalty
  ``BIC_SCALE * dof * log(n)``. Only runs that begin within ``WINDOW`` steps count, and steps
  too close to a time limit are left out;
- the reward, per action, by a one-way analysis of variance at level ``ALPHA``, corrected for
  the number of tests. Without it, states that lead to the same terminal observation with
  opposite payoffs would stay merged.

Looking several runs back matters because a stretch of aliased packets can hide the informative
one. An extension with fewer than ``MIN_VISITS`` steps does not become a context of its own: such
rare extensions stay pooled under their parent, whose noisy estimates would otherwise dominate
early. The model's states are the leaves. Contexts are identified by rolling 64-bit hashes of
their packet prefixes.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import f as f_dist

MAX_DEPTH = 8
START = -2  # a run before the episode's first one
ALPHA = 1e-4  # level of the reward test, before the Bonferroni correction
BIC_SCALE = 0.5  # outcome test: split when G exceeds BIC_SCALE * dof * log(n)
LOOK = 5  # how many runs further back an extension is compared
MIN_VISITS = 10  # a smaller extension stays pooled with its parent's other rare extensions
_MULT = np.uint64(0x9E3779B97F4A7C15)
CENSORED_OUTCOME = np.int64(-1)  # a censored outcome after the action is mixed in (``outcomes``)


def run_history(packets: np.ndarray, depth: int = MAX_DEPTH) -> np.ndarray:
    """``(T, depth)`` packet ids of each step's run and the ``depth - 1`` distinct runs before it."""
    new = np.ones(len(packets), dtype=bool)
    new[1:] = packets[1:] != packets[:-1]
    runs = packets[new]
    position = np.cumsum(new) - 1
    out = np.full((len(packets), depth), START, dtype=np.int64)
    for back in range(depth):
        source = position - back
        ok = source >= 0
        out[ok, back] = runs[source[ok]]
    return out


HORIZONS = (1, 2, 4, 6)
WINDOW = 32  # steps within which the next runs must begin to count as an outcome


CENSORED = np.uint64(0)  # the next h runs pass the end of a truncated episode: no outcome to compare


def future_hashes(packets: np.ndarray, truncated: bool) -> np.ndarray:
    """``(T, len(HORIZONS))`` uint64: the packets of the next h distinct runs, for each h in HORIZONS.

    Only runs that begin within ``WINDOW`` steps count; a later or missing run is "incomplete",
    and after a termination the runs end with an end marker. Both are real outcomes. When the
    time limit cut the episode, a step with fewer than ``WINDOW`` steps left is ``CENSORED`` for
    every horizon. The rule depends on time alone, never on what happened later, so dropping
    those steps does not select some outcomes over others.
    """
    out = np.stack([future_hash(packets, h) for h in HORIZONS], axis=1)
    if truncated:
        out[np.arange(len(packets)) + WINDOW > len(packets) - 1] = CENSORED
    return out


def future_hash(packets: np.ndarray, ahead: int) -> np.ndarray:
    """``(T,)`` uint64 identifying the packets of the ``ahead`` distinct runs after each step's run."""
    new = np.ones(len(packets), dtype=bool)
    new[1:] = packets[1:] != packets[:-1]
    runs, starts = packets[new], np.flatnonzero(new)
    position = np.cumsum(new) - 1
    tick = np.arange(len(packets))
    h = np.full(len(packets), 0x2F0D3, dtype=np.uint64)
    with np.errstate(over="ignore"):
        for step in range(1, ahead + 1):
            source = position + step
            exists = source < len(runs)
            value = np.full(len(packets), -4, dtype=np.int64)  # after the last run: the episode ended
            soon = exists.copy()
            soon[exists] = starts[source[exists]] < tick[exists] + WINDOW
            value[soon] = runs[source[soon]]
            value[exists & ~soon] = -6  # begins too late to count
            h = (h ^ (value + 7).astype(np.uint64)) * _MULT
            h ^= h >> np.uint64(31)
    return h


def outcomes(future: np.ndarray, action: np.ndarray) -> np.ndarray:
    """``(N, len(HORIZONS))`` int64 ids of (action, next h runs); censored entries stay ``CENSORED_OUTCOME``."""
    with np.errstate(over="ignore"):
        mixed = (future ^ (action.astype(np.uint64) * np.uint64(0x9E37))[:, None]).view(np.int64)
    mixed[mixed == CENSORED_OUTCOME] = 0  # a genuine id that collides with the sentinel
    mixed[future == CENSORED] = CENSORED_OUTCOME
    return mixed


def prefix_hashes(history: np.ndarray) -> np.ndarray:
    """``(N, MAX_DEPTH)`` uint64: column ``d - 1`` identifies the depth-``d`` context."""
    out = np.empty(history.shape, dtype=np.uint64)
    h = np.full(len(history), 0x51ED27, dtype=np.uint64)
    with np.errstate(over="ignore"):
        for d in range(history.shape[1]):
            h = (h ^ (history[:, d] + 3).astype(np.uint64)) * _MULT
            h ^= h >> np.uint64(29)
            out[:, d] = h
    return out


def _g_test(parent_hash: np.ndarray, child_hash: np.ndarray, outcome: np.ndarray
            ) -> tuple[np.ndarray, np.ndarray]:
    """Parent contexts whose children have different outcome distributions (penalized likelihood ratio)."""
    parent_keys, parent = np.unique(parent_hash, return_inverse=True)
    child = np.unique(child_hash, return_inverse=True)[1]
    outcomes = np.unique(outcome, return_inverse=True)[1]
    n_out = np.int64(outcomes.max()) + 1
    cell, n_co = np.unique(child * n_out + outcomes, return_counts=True)
    c_of, o_of = cell // n_out, cell % n_out
    child_parent = np.zeros(int(child.max()) + 1, dtype=np.int64)
    child_parent[child] = parent
    p_of = child_parent[c_of]
    n_c = np.bincount(child).astype(float)
    po_keys, po_inv = np.unique(p_of * n_out + o_of, return_inverse=True)
    n_po = np.bincount(po_inv, weights=n_co)[po_inv]
    n_p = np.bincount(parent).astype(float)
    terms = n_co * np.log(n_co * n_p[p_of] / (n_c[c_of] * n_po))
    g = 2.0 * np.bincount(p_of, weights=terms, minlength=len(parent_keys))
    kids = np.bincount(child_parent[np.unique(child)], minlength=len(parent_keys))
    kinds = np.bincount(po_keys // n_out, minlength=len(parent_keys))
    dof = np.maximum((kids - 1) * (kinds - 1), 1)
    split = (kids > 1) & (kinds > 1) & (g > BIC_SCALE * dof * np.log(np.maximum(n_p, 2.0)))
    return parent_keys, split


def _reward_test(parent_hash: np.ndarray, child_hash: np.ndarray, action: np.ndarray, reward: np.ndarray,
                 alpha: float) -> np.ndarray:
    """Parent contexts in which, for some action, the extensions' mean rewards differ (one-way ANOVA)."""
    parent_keys, parent = np.unique(parent_hash, return_inverse=True)
    actions = int(action.max()) + 1
    group = parent * actions + action
    child = np.unique(child_hash, return_inverse=True)[1]
    cell_keys, cell = np.unique(child * (int(group.max()) + 1) + group, return_inverse=True)
    cell_group = cell_keys % (int(group.max()) + 1)
    n = np.bincount(cell).astype(float)
    cell_mean = np.bincount(cell, weights=reward) / n
    group_n = np.bincount(group).astype(float)
    group_mean = np.bincount(group, weights=reward) / np.maximum(group_n, 1)
    cells_per_group = np.bincount(cell_group, minlength=len(group_n))
    # sums of squared deviations, not differences of large sums: exact zeros stay zero
    between = np.bincount(cell_group, weights=n * (cell_mean - group_mean[cell_group]) ** 2, minlength=len(group_n))
    within = np.bincount(group, weights=(reward - cell_mean[cell]) ** 2, minlength=len(group_n))
    k = cells_per_group.astype(float)
    df1, df2 = k - 1, group_n - k
    ok = (df1 >= 1) & (df2 >= 1)
    stat = np.zeros_like(group_n)
    # variance floor relative to the reward scale, so that rounding is never a difference
    floor = 1e-12 * (1.0 + float(np.mean(reward**2)) if reward.size else 1.0)
    stat[ok] = (between[ok] / df1[ok]) / np.maximum(within[ok] / df2[ok], floor)
    significant = np.zeros_like(ok)
    significant[ok] = f_dist.sf(stat[ok], df1[ok], df2[ok]) < alpha
    split = np.zeros(len(parent_keys), dtype=bool)
    split[np.flatnonzero(significant) // actions] = True
    return parent_keys[split]


def grow(hashes: np.ndarray, outcome: np.ndarray, counted: np.ndarray, action: np.ndarray,
         reward: np.ndarray, first: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """Per depth ``d``, the depth-``d`` contexts to extend and the depth-``d + 1`` extensions kept.

    An extension becomes its own context only with at least ``MIN_VISITS`` counted steps; the
    rest of a split context's steps stay together under the context's own hash.

    A depth-``d`` context is extended when its extensions by one to ``LOOK`` runs differ,
    since a run of aliased packets can hide the informative one further back.
    """
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    frontier = np.ones(len(hashes), dtype=bool)
    for depth in range(1, hashes.shape[1]):
        rows = np.flatnonzero(frontier & counted)
        chosen = np.empty(0, dtype=np.uint64)
        if rows.size:
            reach = range(depth, min(depth + LOOK, hashes.shape[1]))
            tests = len(reach) * (outcome.shape[1] + 1)
            found = []
            for column in reach:
                for horizon in range(outcome.shape[1]):
                    # once per run: every step of a run shares the runs that follow it
                    use = rows[first[rows] & (outcome[rows, horizon] != CENSORED_OUTCOME)]
                    if use.size:
                        keys, split = _g_test(hashes[use, depth - 1], hashes[use, column], outcome[use, horizon])
                        found.append(keys[split])
                found.append(_reward_test(hashes[rows, depth - 1], hashes[rows, column], action[rows],
                                          reward[rows], ALPHA / tests))
            chosen = np.unique(np.concatenate(found))
        frontier &= np.isin(hashes[:, depth - 1], chosen)
        children, visits = np.unique(hashes[frontier & counted, depth], return_counts=True)
        kept = children[visits >= MIN_VISITS]
        splits.append((chosen, kept))
        if not chosen.size:
            break
        frontier &= np.isin(hashes[:, depth], kept)
    return splits


def leaves(hashes: np.ndarray, splits: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    """Hash of each step's leaf context under ``splits``."""
    leaf = hashes[:, 0].copy()
    alive = np.ones(len(hashes), dtype=bool)
    for depth, (chosen, kept) in enumerate(splits, start=1):
        if not chosen.size:
            break
        alive &= np.isin(hashes[:, depth - 1], chosen) & np.isin(hashes[:, depth], kept)
        leaf[alive] = hashes[alive, depth]
    return leaf
