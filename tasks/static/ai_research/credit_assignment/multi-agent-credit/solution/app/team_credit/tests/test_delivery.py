"""Delivery-rule inference and reward recovery."""

from __future__ import annotations

import numpy as np
import scipy.sparse as sp

from team_credit.delivery import Hypothesis, aggregation, candidate_rules, delivery_step, fit_rewards


def test_candidate_rules():
    assert candidate_rules(np.array([]), False) == [Hypothesis("immediate")]
    assert candidate_rules(np.array([]), True) == [Hypothesis("episodic")]
    assert candidate_rules(np.array([3, 7, 11]), True) == [Hypothesis("windowed", window=4)]
    assert candidate_rules(np.array([5, 6, 9]), True)[0] == Hypothesis("delayed", delay=5)
    assert candidate_rules(np.array([0, 2]), True) == [Hypothesis("immediate")]


def test_delivery_step_modes():
    t = np.arange(7)
    assert delivery_step(t, 7, Hypothesis("delayed", delay=3)).tolist() == [3, 4, 5, 6, 6, 6, 6]
    assert delivery_step(t, 7, Hypothesis("windowed", window=3)).tolist() == [2, 2, 2, 5, 5, 5, 6]
    assert delivery_step(t, 7, Hypothesis("episodic")).tolist() == [6] * 7


def test_fit_recovers_rewards_under_delay():
    rng = np.random.default_rng(0)
    gamma, rule = 0.9, Hypothesis("delayed", delay=2)
    lengths = rng.integers(4, 9, size=200)
    n = int(lengths.sum())
    ids = rng.integers(5, size=n)
    truth = rng.standard_normal(5)
    G, rows = aggregation(lengths, gamma, rule)
    delivered = np.zeros(n)
    delivered[rows] = G @ truth[ids]
    basis = sp.csr_matrix((np.ones(n), (np.arange(n), ids)), shape=(n, 5))
    w, residual = fit_rewards(lengths, basis, delivered, gamma, rule, 500, 0.0)
    assert residual < 1e-16
    assert np.allclose(w, truth, atol=1e-8)
