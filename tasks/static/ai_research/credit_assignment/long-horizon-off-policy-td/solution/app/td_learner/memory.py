"""Adaptive memory: grow a context of past distinct packets only where it changes what follows.

Each step's history is summarized by the packets of its last ``MAX_DEPTH`` runs (a run is a
stretch of equal consecutive packets). A depth-d context is extended by one run when its
extensions by one to ``LOOK`` runs differ in either of two ways, tested within the context:

- what follows: the action together with the packets of the next h runs, for each h in
  ``HORIZONS``, compared by a likelihood-ratio statistic G against the penalty
  ``BIC_SCALE * dof * log(n)``. Only runs that begin within a window of ``window_for(cap)``
  steps count. A step is compared only if its whole window lies before the shortest time limit
  seen (``eligible``), in every episode, whether it later terminated or was cut: the rule
  depends on the time index alone, never on what happened next;
- the reward, per action, by a one-way analysis of variance at level ``reward_level(n)``,
  corrected for the number of tests. The level shrinks like ``1/n`` once ``n`` exceeds
  ``LEVEL_SCALE``, so that on a fixed problem the test makes finitely many false splits. Without
  this test, states that lead to the same terminal observation with opposite payoffs would stay
  merged.

Looking several runs back matters because a stretch of aliased packets can hide the informative
one. An extension with fewer than ``MIN_VISITS`` steps does not become a context of its own: such
rare extensions stay pooled under their parent, whose noisy estimates would otherwise dominate
early. If a split context keeps no origin step of its own, the steps that still land there (only
final, successor-only steps can) go to one of its kept extensions, the one with the smallest
hash, instead of a state without data (``leaves``). The choice is fixed once the kept extensions
are, so a settled tree stays settled. The model's states are the leaves. Contexts are identified by rolling 64-bit hashes of
their packet prefixes.
"""

from __future__ import annotations

import numpy as np
from scipy.stats import f as f_dist

MAX_DEPTH = 8
START = -2  # a run before the episode's first one
ALPHA = 1e-4  # level of the reward test, before the Bonferroni correction and the 1/n decay
LEVEL_SCALE = 100_000  # the reward test's level falls like LEVEL_SCALE / n beyond this many steps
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
WINDOW = 32  # steps within which the next runs must begin to count as an outcome (at most)


def window_for(cap: int | None) -> int:
    """The outcome window: ``WINDOW``, or half the shortest time limit seen if that is shorter."""
    return WINDOW if cap is None else int(min(WINDOW, max(2, cap // 2)))


def eligible(tick: np.ndarray, cap: int | None, window: int) -> np.ndarray:
    """Steps whose whole outcome window ends before the time limit ``cap`` (all steps if none was seen).

    The same rule applies to every episode, terminated or cut, so it depends on the time index
    alone. A step's outcome is then a function of the ``window`` steps from it on, none of which
    a time limit can cut.
    """
    if cap is None:
        return np.ones(len(tick), dtype=bool)
    return tick + window <= cap


def future_hashes(packets: np.ndarray, terminated: bool, window: int = WINDOW) -> np.ndarray:
    """``(T, len(HORIZONS))`` uint64: the packets of the next h distinct runs, for each h in HORIZONS.

    Only runs that begin within ``window`` steps count. A run that begins later, or that the
    episode never reached because the time limit came first, is "beyond the window"; after a
    termination inside the window the runs end with an end marker.
    """
    return np.stack([future_hash(packets, h, terminated, window) for h in HORIZONS], axis=1)


def future_hash(packets: np.ndarray, ahead: int, terminated: bool = False, window: int = WINDOW) -> np.ndarray:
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
            value = np.full(len(packets), -6, dtype=np.int64)  # beyond the window, or never reached
            soon = exists.copy()
            soon[exists] = starts[source[exists]] < tick[exists] + window
            value[soon] = runs[source[soon]]
            if terminated:  # the last run is the terminal one: after it, the episode has ended
                value[~exists & (starts[-1] < tick + window)] = -4
            h = (h ^ (value + 7).astype(np.uint64)) * _MULT
            h ^= h >> np.uint64(31)
    return h


def outcomes(future: np.ndarray, action: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """``(N, len(HORIZONS))`` int64 ids of (action, next h runs); rows outside ``keep`` are ``CENSORED_OUTCOME``."""
    with np.errstate(over="ignore"):
        mixed = (future ^ (action.astype(np.uint64) * np.uint64(0x9E37))[:, None]).view(np.int64)
    mixed[mixed == CENSORED_OUTCOME] = 0  # a genuine id that collides with the sentinel
    mixed[~keep] = CENSORED_OUTCOME
    return mixed


def reward_level(n: int, tests: int) -> float:
    """The reward test's level: ``ALPHA / tests``, shrinking like ``1/n`` beyond ``LEVEL_SCALE`` steps.

    Under no difference the F statistic stays of order ``log log n`` (law of the iterated
    logarithm over iid episodes), below a critical value growing like ``log n``, so on a fixed
    problem false splits stop; a real difference gives a statistic growing like ``n``. A fixed
    level would keep making false splits. The level is not an exact error rate: steps within an
    episode are dependent and errors need not be normal.
    """
    return ALPHA / tests * min(1.0, LEVEL_SCALE / max(n, 1))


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
         reward: np.ndarray, first: np.ndarray) -> list[tuple[np.ndarray, ...]]:
    """Per depth ``d``: the depth-``d`` contexts to extend, the depth-``d + 1`` extensions kept, and
    the extended contexts with no counted step left under their own hash together with the kept
    extension that takes their remaining steps (``empty``, ``heir``).

    An extension becomes its own context only with at least ``MIN_VISITS`` counted steps; the
    rest of a split context's steps stay together under the context's own hash.

    A depth-``d`` context is extended when its extensions by one to ``LOOK`` runs differ,
    since a run of aliased packets can hide the informative one further back.
    """
    splits: list[tuple[np.ndarray, ...]] = []
    frontier = np.ones(len(hashes), dtype=bool)
    total = int(counted.sum())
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
                                          reward[rows], reward_level(total, tests)))
            chosen = np.unique(np.concatenate(found))
        frontier &= np.isin(hashes[:, depth - 1], chosen)
        children, visits = np.unique(hashes[frontier & counted, depth], return_counts=True)
        kept = children[visits >= MIN_VISITS]
        splits.append((chosen, kept, *_heirs(hashes[frontier & counted, depth - 1],
                                              hashes[frontier & counted, depth], chosen, kept)))
        if not chosen.size:
            break
        frontier &= np.isin(hashes[:, depth], kept)
    return splits


def _heirs(parent: np.ndarray, child: np.ndarray, chosen: np.ndarray, kept: np.ndarray
           ) -> tuple[np.ndarray, np.ndarray]:
    """Extended contexts whose counted steps all went to kept extensions, and each one's heir among them.

    The heir is the kept extension with the smallest hash: an arbitrary but fixed choice, so that
    it cannot alternate between regrowths as visit counts would when two extensions are equally
    common.

    ``parent`` and ``child`` are the depth-``d`` and depth-``d + 1`` hashes of the counted steps
    under the extended contexts.
    """
    in_kept = np.isin(child, kept)
    empty = np.setdiff1d(chosen, np.unique(parent[~in_kept]))
    if not empty.size:
        return empty, np.empty(0, dtype=np.uint64)
    use = in_kept & np.isin(parent, empty)
    pairs = np.unique(np.stack([parent[use], child[use]]), axis=1)  # sorted by parent, then child
    best = np.r_[True, pairs[0, 1:] != pairs[0, :-1]]
    return pairs[0, best], pairs[1, best]


def leaves(hashes: np.ndarray, splits: list[tuple[np.ndarray, ...]]) -> np.ndarray:
    """Hash of each step's leaf context under ``splits``.

    A step that stops at an extended context with no counted step of its own moves to that
    context's heir, repeatedly if the heir is such a context too (each move goes one level deeper).
    """
    leaf = hashes[:, 0].copy()
    alive = np.ones(len(hashes), dtype=bool)
    for depth, (chosen, kept, *_) in enumerate(splits, start=1):
        if not chosen.size:
            break
        alive &= np.isin(hashes[:, depth - 1], chosen) & np.isin(hashes[:, depth], kept)
        leaf[alive] = hashes[alive, depth]
    empty = np.concatenate([s[2] for s in splits if len(s) > 2] or [np.empty(0, dtype=np.uint64)])
    if empty.size:
        heir = np.concatenate([s[3] for s in splits if len(s) > 2])
        order = np.argsort(empty)
        empty, heir = empty[order], heir[order]
        for _ in range(len(splits)):
            move = np.isin(leaf, empty)
            if not move.any():
                break
            leaf[move] = heir[np.searchsorted(empty, leaf[move])]
    return leaf
