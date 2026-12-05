"""Unit tests: the forward-view statistics equal the backward-view sums, and the learner contract."""

from __future__ import annotations

import numpy as np
from credit_lab import envs, runner
from credit_lab.sampling import sample_episodes

from td_learner import make_learner
from td_learner.episode import expected_next, localize
from td_learner.lstd import episode_statistics


def backward_statistics(ep, lam):
    d = int(ep.feature_index.max()) + 1
    A, b, e = np.zeros((d, d)), np.zeros(d), np.zeros(d)
    for t in range(ep.actions.size):
        a = ep.actions[t]
        if t > 0:
            e *= ep.discounts[t - 1] * lam * ep.target_probs[t, a]
        phi = np.zeros(d)
        np.add.at(phi, ep.feature_index[t, a], ep.feature_value[t, a])
        bar = np.zeros(d)
        ix, v = expected_next(ep.feature_index[t + 1], ep.feature_value[t + 1], ep.target_probs[t + 1])
        np.add.at(bar, ix, v)
        e += phi
        A += np.outer(e, ep.discounts[t] * bar - phi)
        b += e * ep.rewards[t]
    return A, b


def test_forward_view_matches_backward_view():
    inst = envs.umbrella(length=12, n_distractors=2, noise=0.5, gamma=0.95, epsilon=0.4, feature="random", seed=3)
    ep = sample_episodes(inst, inst.behavior(), inst.target, 1, np.random.default_rng(0))[0]
    local = localize(ep.feature_index, ep.feature_value)
    A_loc, b_loc = episode_statistics(local, ep.actions, ep.rewards, ep.discounts, ep.target_probs, 0.8)
    A, b = backward_statistics(ep, 0.8)
    sup = local.support
    assert np.allclose(A[np.ix_(sup, sup)], A_loc) and np.allclose(b[sup], b_loc)


def test_tabular_least_squares_reaches_q_pi():
    inst = envs.key_door(length=10, n_distractors=1, noise=0.0, gamma=0.9, epsilon=0.3, feature="one_hot", seed=1)
    result = runner.run(inst, make_learner, "evaluation", step_budget=20_000, seed=0)
    assert result.metric[-1] < 0.01


def test_q_values_is_pure_and_deterministic():
    inst = envs.baird()
    r1 = runner.run(inst, make_learner, "evaluation", step_budget=5_000, seed=0)
    r2 = runner.run(inst, make_learner, "evaluation", step_budget=5_000, seed=0)
    assert np.array_equal(r1.metric, r2.metric)


def test_regularization_bias_vanishes():
    """The solve's error against the exact fixed point shrinks as eta / n does (Lemma 2)."""
    from td_learner.lstd import solve
    rng = np.random.default_rng(0)
    A = -np.eye(6) + 0.3 * rng.normal(size=(6, 6))
    b = rng.normal(size=6)
    exact = np.linalg.solve(A, -b)
    errors = [np.linalg.norm(solve(A, b, 1.0 / n, 2) - exact) for n in (1, 10, 100, 1000)]
    assert all(later < earlier for earlier, later in zip(errors, errors[1:]))
    assert errors[-1] < 1e-4 * errors[0]
