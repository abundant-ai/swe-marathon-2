"""coop_lab's exact solvers against brute-force enumeration on small games of every family."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from coop_lab import exact
from coop_lab.families import make_game
from coop_lab.game import all_joint_actions, mean_reward, scope_action_index
from coop_lab.policies import random_policy

GAMES = [
    ("climb", {"num_agents": 2, "num_actions": 3, "stages": 4}),
    ("relay", {"num_agents": 3, "length": 5, "distractors": 1, "gamma": 0.97}),
    ("coalition", {"num_agents": 3, "structure": "complements", "rounds": 3}),
    ("coupled_grid", {"num_agents": 2, "cells": 3, "degree": 1, "horizon": 10}),
    ("random_game", {"num_agents": 3, "values": 4, "num_actions": 2, "coupling": 2}),
    ("partial", {"variant": "dec_tiger"}),
    ("partial", {"variant": "meeting", "num_agents": 2, "cells": 3}),
]


def brute_transition(game) -> np.ndarray:
    """P[s, joint, s'] by multiplying factor tables."""
    S, A, N = game.num_states, game.num_actions, game.num_agents
    joint = all_joint_actions(N, A)
    out = np.zeros((S, len(joint), S))
    for s in range(S):
        for j, a in enumerate(joint):
            dist = np.ones(1)
            for f in game.factors:
                row = f.table[s, scope_action_index(a[None], f.scope, A)[0]]
                dist = np.outer(dist, row).ravel()
            out[s, j] = dist
    return out


@pytest.mark.parametrize("family,params", GAMES)
def test_values_and_credit_match_enumeration(family, params):
    game = make_game(family, **params)
    rng = np.random.default_rng(0)
    probs = exact.policy_probs(game, random_policy(game, rng))
    V = exact.evaluate_policy(game, probs)
    S, N, A = game.num_states, game.num_agents, game.num_actions
    joint = all_joint_actions(N, A)
    P = brute_transition(game)
    cont = game.gamma * (1 - game.end_prob)
    R = np.stack([mean_reward(game, np.full(len(joint), s), joint) for s in range(S)])
    Vn = np.where(game.terminal, 0.0, V)
    Q = R + cont[:, None] * (P @ Vn)
    pj = np.prod(probs[:, np.arange(N)[None, :], joint], axis=2)
    assert np.allclose(np.where(game.terminal, 0.0, (pj * Q).sum(1)), V, atol=1e-9)
    states = rng.integers(S, size=12)
    states = states[~game.terminal[states]]
    actions = rng.integers(A, size=(len(states), N))
    truth = exact.step_truth(game, V, probs, states, actions)
    for k, (s, a) in enumerate(zip(states, actions)):
        def v(keep):
            total = 0.0
            for j, b in enumerate(joint):
                w = 1.0
                for i in range(N):
                    w *= (1.0 if b[i] == a[i] else 0.0) if i in keep else probs[s, i, b[i]]
                total += w * Q[s, j]
            return total - V[s]
        everyone = set(range(N))
        for i in range(N):
            assert np.isclose(truth.counterfactual[k, i], v(everyone) - v(everyone - {i}), atol=1e-9)
            from math import factorial
            phi = 0.0
            others = sorted(everyone - {i})
            for size in range(N):
                for C in itertools.combinations(others, size):
                    w = factorial(size) * factorial(N - size - 1) / factorial(N)
                    phi += w * (v(set(C) | {i}) - v(set(C)))
            assert np.isclose(truth.shapley[k, i], phi, atol=1e-9)
        assert np.isclose(truth.shapley[k].sum(), truth.advantage[k], atol=1e-9)


def test_optimal_values_dominate_policies():
    game = make_game("coupled_grid", num_agents=2, cells=3, horizon=10)
    star = exact.optimal_values(game)
    rng = np.random.default_rng(1)
    for _ in range(3):
        V = exact.evaluate_policy(game, exact.policy_probs(game, random_policy(game, rng)))
        assert np.all(V <= star + 1e-9)
