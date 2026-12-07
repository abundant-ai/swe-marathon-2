"""Exact quantities of an instance, in closed form and by exhaustive search.

``exact_quantities`` returns each family's closed-form analysis. ``solve`` finds
the same quantities by exact dynamic programming over beliefs on the latent
model, for any family; it enumerates every history and is meant for small
instances (episodes of a few dozen steps). The two agree on every family; the
package's own tests compare them over grids of small instances.

Definitions used by both (``h_t`` is the history of observations and actions
up to the observation at step ``t``; values are expected undiscounted returns
to the end of the episode):

* R*, the optimal return, and R_chance, the best return when the delayed
  decision is drawn uniformly from its options and every other action is
  optimal.
* Memory length: the largest, over the histories reached when the delayed
  decision takes any of its options and every other action is optimal, of
  the smallest window ``k`` such that the last ``k`` observations, with the
  actions taken between them, determine Q*(h_t, .). A window that reaches the
  first step of the episode also shows that it does. The policy memory length
  is the same for the set of optimal actions.
* Credit-assignment length (Ni et al. 2023, Definition 2): the largest, over
  the same histories, of the smallest ``k`` such that every action maximizing
  the expected sum of the next ``k`` rewards (acting optimally afterwards) is
  optimal.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from delay_lab.families.base import ExactQuantities, Family

TOL = 1e-9


def exact_quantities(family: Family) -> ExactQuantities:
    """Closed-form exact quantities of ``family``."""
    return family.exact()


Belief = tuple[tuple[float, tuple[int, ...]], ...]


@dataclass
class _Search:
    """Memoized belief search over one family's latent model (internal to :func:`solve`)."""

    family: Family
    keys: tuple[str, ...]
    actions: tuple[int, ...]

    def __post_init__(self) -> None:
        self.values: dict[tuple[Belief, bool], float] = {}
        self.children_cache: dict[tuple[Belief, int], tuple[float, list[tuple[float, int, Belief]]]] = {}
        self.future: dict[tuple[Belief, int], np.ndarray] = {}

    def arrays(self, belief: Belief) -> dict[str, np.ndarray]:
        return {k: np.array([s[i] for _, s in belief], np.int64) for i, k in enumerate(self.keys)}

    def children(self, belief: Belief, action: int) -> tuple[float, list[tuple[float, int, Belief]]]:
        """Expected reward of ``action`` and the next beliefs, one per observation symbol."""
        key = (belief, action)
        if key in self.children_cache:
            return self.children_cache[key]
        probs = np.array([p for p, _ in belief])
        result = self.family.step(self.arrays(belief), np.full(len(belief), action, np.int64))
        reward = float(probs @ result.mean_reward)
        alive = ~result.terminal
        groups: dict[int, list[tuple[float, tuple[int, ...]]]] = defaultdict(list)
        if alive.any():
            symbols = self.family.symbols({k: v[alive] for k, v in result.state.items()})
            states = np.stack([result.state[k][alive] for k in self.keys], axis=1)
            for p, sym, st in zip(probs[alive], symbols, states, strict=True):
                groups[int(sym)].append((float(p), tuple(int(v) for v in st)))
        out = []
        for sym, members in sorted(groups.items()):
            mass = sum(p for p, _ in members)
            out.append((mass, sym, tuple(sorted((round(p / mass, 12), s) for p, s in members))))
        self.children_cache[key] = (reward, out)
        return reward, out

    def is_decision(self, belief: Belief) -> bool:
        return bool(self.family.decision(self.arrays(belief)).any())

    def q(self, belief: Belief, action: int, chance: bool) -> float:
        reward, kids = self.children(belief, action)
        return reward + sum(mass * self.value(child, chance) for mass, _, child in kids)

    def value(self, belief: Belief, chance: bool = False) -> float:
        key = (belief, chance)
        if key not in self.values:
            if chance and self.is_decision(belief):
                options = self.family.decision_options()
                self.values[key] = float(np.mean([self.q(belief, a, chance) for a in options]))
            else:
                self.values[key] = max(self.q(belief, a, chance) for a in self.actions)
        return self.values[key]

    def qs(self, belief: Belief) -> np.ndarray:
        return np.array([self.q(belief, a, False) for a in self.actions])

    def greedy(self, belief: Belief) -> int:
        """The lowest-numbered optimal action (the optimal policy used for credit lengths)."""
        q = self.qs(belief)
        return self.actions[int(np.flatnonzero(q >= q.max() - TOL)[0])]

    def rewards_ahead(self, belief: Belief, action: int) -> np.ndarray:
        """Expected reward at each future step after taking ``action``, then the greedy optimal policy."""
        key = (belief, action)
        if key not in self.future:
            reward, kids = self.children(belief, action)
            tails = [mass * self.rewards_ahead(child, self.greedy(child)) for mass, _, child in kids]
            length = max((len(t) for t in tails), default=0)
            total = np.zeros(1 + length)
            total[0] = reward
            for tail in tails:
                total[1:1 + len(tail)] += tail
            self.future[key] = total
        return self.future[key]


def _initial_beliefs(family: Family, keys: tuple[str, ...]) -> list[tuple[float, int, Belief]]:
    probs, state = family.initial()
    symbols = family.symbols(state)
    groups: dict[int, list[tuple[float, tuple[int, ...]]]] = defaultdict(list)
    for i, sym in enumerate(symbols):
        groups[int(sym)].append((float(probs[i]), tuple(int(state[k][i]) for k in keys)))
    out = []
    for sym, members in sorted(groups.items()):
        mass = sum(p for p, _ in members)
        out.append((mass, sym, tuple(sorted((round(p / mass, 12), s) for p, s in members))))
    return out


def _window_length(records: list[tuple[tuple, tuple]], max_len: int) -> int:
    """Smallest window k such that equal last-k windows always carry equal targets."""
    for k in range(1, max_len + 1):
        seen: dict[tuple, tuple] = {}
        consistent = True
        for history, target in records:
            n_obs = (len(history) + 1) // 2
            window = history[max(0, len(history) - (2 * k - 1)):]
            if k >= n_obs:
                window = ("start", *window)
            if seen.setdefault(window, target) != target:
                consistent = False
                break
        if consistent:
            return k
    return max_len


def solve(family: Family, max_beliefs: int = 200_000) -> ExactQuantities:
    """Exact quantities of ``family`` by exhaustive belief search; for small instances.

    Args:
        family: Any family instance.
        max_beliefs: Safety cap on the number of distinct beliefs searched.

    Returns:
        The same quantities as :func:`exact_quantities`, computed from the
        latent model alone.

    Raises:
        ValueError: The search exceeds ``max_beliefs``.
    """
    _, state = family.initial()
    keys = tuple(sorted(state))
    search = _Search(family, keys, tuple(range(max(family.num_semantic_actions, family.wait_action + 1))))
    starts = _initial_beliefs(family, keys)
    optimal = sum(mass * search.value(b) for mass, _, b in starts)
    chance = sum(mass * search.value(b, chance=True) for mass, _, b in starts)
    q_records, policy_records, credits, gaps = [], [], [1], []
    longest = 0
    stack = [(b, (sym,), 0) for _, sym, b in starts]
    while stack:
        belief, history, depth = stack.pop()
        if len(search.values) > max_beliefs:
            raise ValueError("instance too large for exhaustive search")
        q = search.qs(belief)
        rounded = tuple(np.round(q, 9))
        best = tuple(np.flatnonzero(q >= q.max() - TOL))
        q_records.append((history, rounded))
        policy_records.append((history, best))
        horizon = [search.rewards_ahead(belief, a) for a in search.actions]
        width = max(len(h) for h in horizon)
        sums = np.array([np.cumsum(np.pad(h, (0, width - len(h)))) for h in horizon])
        for k in range(1, width + 1):
            col = sums[:, k - 1]
            if set(np.flatnonzero(col >= col.max() - TOL)) <= set(best):
                credits.append(k)
                break
        if search.is_decision(belief):
            arrays = search.arrays(belief)
            correct = int(family.correct_option(arrays)[0])
            others = [q[a] for a in family.decision_options() if a != correct]
            gaps.append(q[correct] - max(others))
        # Follow the optimal policy, except that the delayed decision takes every option.
        actions = family.decision_options() if search.is_decision(belief) else (search.greedy(belief),)
        longest = max(longest, depth + 1)
        for action in actions:
            _, kids = search.children(belief, action)
            for _, sym, child in kids:
                stack.append((child, (*history, action, sym), depth + 1))
    max_len = longest + 1
    memory = _window_length(q_records, max_len)
    policy_memory = _window_length(policy_records, max_len)
    limit = int(family.exact().time_limit)
    return ExactQuantities(float(optimal), float(chance), memory, policy_memory, max(credits),
                           float(min(gaps)) if gaps else float("nan"), longest, limit)
