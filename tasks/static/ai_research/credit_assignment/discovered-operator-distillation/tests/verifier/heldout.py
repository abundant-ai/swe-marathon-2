"""Held-out environment families, built on rulelab's ``FiniteMDP`` and never shipped with it.

Every builder stays inside the public ranges: at most 2,000 states, 2-8
actions, rewards in [-10, 10], noise up to 2, gamma in [0.9, 0.999], episodes
of at most 1,500 steps, and epsilon-soft behavior with epsilon in [0.05, 0.6].
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from rulelab.mdp import TERMINAL, FiniteMDP, Instance


def _favoring(rng: np.random.Generator, S: int, A: int, favor: float, favored: np.ndarray) -> np.ndarray:
    base = np.full((S, A), (1.0 - favor) / A)
    base[np.arange(S), favored] += favor
    return base


def _start(S: int, states: list[int]) -> np.ndarray:
    start = np.zeros(S)
    start[states] = 1.0 / len(states)
    return start


def lottery(n_lotteries: int, delay: int, noise: float, gamma: float, epsilon: float, favor: float,
            seed: int) -> Instance:
    """Lotteries with stochastic delays and stochastic payouts.

    The first action picks lottery i, a chain of m_i states in which every
    action advances with probability 0.5 and stays otherwise, so the delay is
    random with mean about 2 m_i. Leaving the chain pays 2 r_i or 0 with equal
    probability. The target policy prefers the best lottery; exploration
    favors a random action.
    """
    A, D = int(n_lotteries), int(delay)
    rng = np.random.default_rng(seed)
    lengths = [max(1, round(D / 2 * (i + 1) / A)) for i in range(A)]
    S = 1 + sum(lengths)
    nxt = np.full((S, A, 2), TERMINAL, dtype=np.int64)
    prob = np.zeros((S, A, 2))
    rew = np.zeros((S, A, 2))
    means = rng.uniform(-2.0, 5.0, size=A)
    s = 1
    for i, m in enumerate(lengths):
        nxt[0, i, 0], prob[0, i, 0] = s, 1.0
        for j in range(m):
            here = s + j
            nxt[here, :, 0] = here  # stay
            nxt[here, :, 1] = here + 1 if j < m - 1 else TERMINAL
            prob[here, :, :] = 0.5
            if j == m - 1:  # the last state always exits, paying 2 r or 0 with equal probability
                nxt[here, :, 0] = TERMINAL
                rew[here, :, 0] = 2 * means[i]
                rew[here, :, 1] = 0.0
                prob[here, :, :] = 0.5
        s += m
    target = rng.dirichlet(np.ones(A), size=S)
    best = int(np.argmax(means * gamma ** (2.0 * np.array(lengths))))
    target[0] = 0.4 / max(A - 1, 1)
    target[0, best] = 0.6
    target[0] /= target[0].sum()
    base = _favoring(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S, [0]), name="lottery")
    return Instance(mdp, target, base, float(epsilon), "lottery", {})


def two_room(size: int, slip: float, gamma: float, epsilon: float, favor: float, seed: int) -> Instance:
    """Two square rooms joined by a door; reaching the far corner pays 1.

    Four actions (up, down, left, right) succeed with probability 1 - slip
    and otherwise move in a random direction. Each step costs 0.01. Episodes
    are cut after min(1500, 8 * size^2) steps. The target policy is a softmax
    of the negative distance to the goal; exploration favors a random action.
    """
    n = int(size)
    rng = np.random.default_rng(seed)
    W, H = 2 * n + 1, n
    door = n // 2
    cells = [(x, y) for y in range(H) for x in range(W) if x != n or y == door]
    index = {c: i for i, c in enumerate(cells)}
    S, A = len(cells), 4
    goal = index[(W - 1, H - 1)]
    moves = [(0, -1), (0, 1), (-1, 0), (1, 0)]

    def step(c: tuple[int, int], d: int) -> int:
        x, y = c[0] + moves[d][0], c[1] + moves[d][1]
        return index.get((x, y), index[c])

    nxt = np.zeros((S, A, 4), dtype=np.int64)
    prob = np.zeros((S, A, 4))
    rew = np.full((S, A, 4), -0.01)
    for c, s in index.items():
        for a in range(A):
            for d in range(4):
                to = step(c, d)
                nxt[s, a, d] = TERMINAL if to == goal else to
                prob[s, a, d] = (1 - slip) * (d == a) + slip / 4
                if to == goal:
                    rew[s, a, d] = 1.0
    # distances to the goal by breadth-first search over deterministic moves
    predecessors: dict[int, set[int]] = {s: set() for s in index.values()}
    for c, s in index.items():
        for d in range(4):
            predecessors[step(c, d)].add(s)
    dist = np.full(S, 10.0 * S)
    dist[goal] = 0
    frontier = [goal]
    while frontier:
        nxt_frontier = []
        for g in frontier:
            for s in predecessors[g]:
                if dist[s] > dist[g] + 1:
                    dist[s] = dist[g] + 1
                    nxt_frontier.append(s)
        frontier = nxt_frontier
    pref = np.array([[-dist[step(c, a)] for a in range(A)] for c in cells]) * 2.0
    target = np.exp(pref - pref.max(axis=1, keepdims=True))
    target /= target.sum(axis=1, keepdims=True)
    base = _favoring(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, 0.0, float(gamma), _start(S, [index[(0, 0)]]), min(1500, 8 * n * n),
                    name="two_room")
    return Instance(mdp, target, base, float(epsilon), "two_room", {})


def loop_trap(length: int, noise: float, gamma: float, epsilon: float, favor: float, seed: int) -> Instance:
    """A corridor with forward, stay and back actions; back moves two cells toward the start.

    Leaving the last cell pays 1. The target policy mostly moves forward;
    exploration favors staying or going back, so behavior episodes loop for
    a long time before reaching the end. Episodes are cut at 1,500 steps.
    """
    L = int(length)
    rng = np.random.default_rng(seed)
    S, A = L, 3
    nxt = np.zeros((S, A, 1), dtype=np.int64)
    prob = np.ones((S, A, 1))
    rew = np.zeros((S, A, 1))
    for s in range(S):
        nxt[s, 0, 0] = s + 1 if s < S - 1 else TERMINAL
        nxt[s, 1, 0] = s
        nxt[s, 2, 0] = max(s - 2, 0)
    rew[S - 1, 0, 0] = 1.0
    target = np.tile([0.8, 0.1, 0.1], (S, 1))
    base = _favoring(rng, S, A, favor, rng.integers(1, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S, [0]), 1500, name="loop_trap")
    return Instance(mdp, target, base, float(epsilon), "loop_trap", {})


def sign_switch(length: int, n_actions: int, noise: float, gamma: float, epsilon: float, favor: float,
                seed: int) -> Instance:
    """Two corridors whose per-step and final rewards have opposite signs.

    Action 0 at the start enters a corridor paying +0.05 per step and -c at
    the end; any other action enters one paying 0 per step and +1 at the end,
    with c chosen so that the first corridor is worse under gamma. Inside the
    corridors every action moves forward. The target policy is random per
    state; exploration favors a random action.
    """
    L, A = int(length), int(n_actions)
    rng = np.random.default_rng(seed)
    S = 1 + 2 * (L - 1)
    nxt = np.full((S, A, 1), TERMINAL, dtype=np.int64)
    prob = np.ones((S, A, 1))
    rew = np.zeros((S, A, 1))
    nxt[0, 0, 0], nxt[0, 1:, 0] = 1, 2
    gains = 0.05 * (1 - gamma ** (L - 1)) / (1 - gamma)
    penalty = min(10.0, (gains + 0.5) / gamma ** (L - 1))
    for p in range(1, L):
        for c in (0, 1):
            s = 1 + 2 * (p - 1) + c
            if p < L - 1:
                nxt[s, :, 0] = s + 2
            if c == 0:
                rew[s, :, 0] = 0.05 if p < L - 1 else -penalty
            elif p == L - 1:
                rew[s, :, 0] = 1.0
    target = rng.dirichlet(np.ones(A), size=S)
    base = _favoring(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S, [0]), name="sign_switch")
    return Instance(mdp, target, base, float(epsilon), "sign_switch", {})


def layered_random(depth: int, width: int, n_actions: int, noise: float, gamma: float, epsilon: float,
                   favor: float, seed: int) -> Instance:
    """A random layered MDP whose behavior favors actions the target policy never takes.

    ``depth`` layers of ``width`` states; each pair moves to two random states
    of the next layer, and the last layer terminates. About 20% of pairs pay
    N(0, 1). In each state the target policy puts zero probability on about a
    third of the actions, and exploration favors one of those.
    """
    d, w, A = int(depth), int(width), int(n_actions)
    rng = np.random.default_rng(seed)
    S = d * w
    nxt = np.full((S, A, 2), TERMINAL, dtype=np.int64)
    prob = np.zeros((S, A, 2))
    prob[:, :, 0] = 1.0
    rew = np.zeros((S, A, 2))
    for layer in range(d - 1):
        for s in range(layer * w, (layer + 1) * w):
            for a in range(A):
                nxt[s, a] = (layer + 1) * w + rng.choice(w, size=2, replace=w < 2)
                split = rng.uniform(0.2, 0.8)
                prob[s, a] = [split, 1 - split]
    pay = np.where(rng.uniform(size=(S, A)) < 0.2, rng.normal(size=(S, A)), 0.0)
    rew[:] = pay[:, :, None]
    target = rng.dirichlet(np.ones(A), size=S)
    never = rng.uniform(size=(S, A)) < 1 / 3
    never[np.arange(S), rng.integers(0, A, size=S)] = False  # keep at least one action
    target = np.where(never, 0.0, target)
    target /= target.sum(axis=1, keepdims=True)
    favored = np.array([rng.choice(np.flatnonzero(row)) if row.any() else rng.integers(A) for row in never])
    base = _favoring(rng, S, A, favor, favored)
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S, list(range(w))), name="layered_random")
    return Instance(mdp, target, base, float(epsilon), "layered_random", {})


HELDOUT: dict[str, Callable[..., Instance]] = {
    "lottery": lottery,
    "two_room": two_room,
    "loop_trap": loop_trap,
    "sign_switch": sign_switch,
    "layered_random": layered_random,
}
