"""The credit algebra against brute-force enumeration."""

from __future__ import annotations

import itertools
from math import factorial

import numpy as np

from team_credit.credit import coalition_table, credits, marginal_values


def brute(c, g, seen, delta, action, probs):
    """Coalition values by enumerating every joint action."""
    N, A = g.shape
    def q(b):
        out = c + sum(g[i, b[i]] for i in range(N))
        for m in range(len(delta)):
            if tuple(seen[m]) == tuple(b):
                out += delta[m]
        return out
    table = np.zeros(2 ** N)
    for index in range(2 ** N):
        redraw = [(index >> (N - 1 - i)) & 1 for i in range(N)]
        total = 0.0
        for b in itertools.product(range(A), repeat=N):
            weight = 1.0
            for i in range(N):
                if redraw[i]:
                    weight *= probs[i, b[i]]
                elif b[i] != action[i]:
                    weight = 0.0
            if weight:
                total += weight * q(b)
        table[index] = total
    return table


def test_coalition_table_matches_enumeration():
    rng = np.random.default_rng(0)
    for N, A in ((2, 3), (3, 2), (4, 3)):
        g = rng.standard_normal((N, A))
        seen = np.unique(rng.integers(A, size=(6, N)), axis=0)
        delta = rng.standard_normal(len(seen))
        action = rng.integers(A, size=N)
        probs = rng.dirichlet(np.ones(A), size=N)
        table = coalition_table(0.7, g, seen, delta, action, probs)
        assert np.allclose(table, brute(0.7, g, seen, delta, action, probs))


def test_shapley_efficiency_and_counterfactual():
    rng = np.random.default_rng(1)
    N, A = 4, 3
    g = rng.standard_normal((N, A))
    seen = np.unique(rng.integers(A, size=(10, N)), axis=0)
    delta = rng.standard_normal(len(seen))
    action = rng.integers(A, size=N)
    probs = rng.dirichlet(np.ones(A), size=N)
    table = coalition_table(0.0, g, seen, delta, action, probs)
    shapley, counterfactual = credits(table, N)
    assert np.isclose(shapley.sum(), table[0] - table[-1])  # efficiency: sums to the advantage
    for i in range(N):
        assert np.isclose(counterfactual[i], table[0] - table[1 << (N - 1 - i)])
    # Shapley by definition.
    v = lambda keep: table[sum(1 << (N - 1 - j) for j in range(N) if j not in keep)] - table[-1]
    for i in range(N):
        others = [j for j in range(N) if j != i]
        total = 0.0
        for k in range(N):
            for C in itertools.combinations(others, k):
                total += factorial(k) * factorial(N - k - 1) / factorial(N) * (v(set(C) | {i}) - v(set(C)))
        assert np.isclose(shapley[i], total)


def test_marginal_values():
    rng = np.random.default_rng(2)
    X, N, A = 3, 3, 2
    c = rng.standard_normal(X)
    g = rng.standard_normal((X, N, A))
    probs = rng.dirichlet(np.ones(A), size=(X, N))
    pair_state = np.array([0, 0, 2])
    pair_actions = rng.integers(A, size=(3, N))
    delta = rng.standard_normal(3)
    out = marginal_values(c, g, pair_state, pair_actions, delta, probs, agent=1)
    for x in range(X):
        for a in range(A):
            total = 0.0
            for b in itertools.product(range(A), repeat=N):
                if b[1] != a:
                    continue
                w = probs[x, 0, b[0]] * probs[x, 2, b[2]]
                q = c[x] + sum(g[x, i, b[i]] for i in range(N))
                q += sum(delta[m] for m in range(3) if pair_state[m] == x and tuple(pair_actions[m]) == b)
                total += w * q
            assert np.isclose(out[x, a], total)
