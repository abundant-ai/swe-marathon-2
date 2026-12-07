"""Pooled reward estimates."""

import numpy as np

from delay_agent.config import CONFIG
from delay_agent.rewards import CellStats, pooled_means


def _cells(rows):
    """rows: (state, node, symbol, action, ends, tau, rewards list)."""
    cols = list(zip(*rows))
    rewards = cols[6]
    n = np.array([len(r) for r in rewards], float)
    total = np.array([np.sum(r) for r in rewards])
    squares = np.array([np.sum(np.square(r)) for r in rewards])
    node = np.array(cols[1])
    ancestors = np.stack([np.zeros_like(node), node])
    return CellStats(np.array(cols[0]), node, np.array(cols[2]), np.array(cols[3]), np.array(cols[4]),
                     np.array(cols[5]), ancestors, n, total, squares)


def test_noise_cells_pool_to_a_shared_mean():
    rng = np.random.default_rng(1)
    rows = [(i, 1 + i % 2, 5, 0, 0, i, rng.normal(0, 1, 4)) for i in range(200)]
    est = pooled_means(_cells(rows), CONFIG.z_thresholds, CONFIG.min_cell_count, CONFIG.prior_weight)
    assert np.ptp(est) < 1e-12  # one value for every distractor cell
    assert abs(est[0]) < 0.25


def test_memory_dependent_payoff_is_kept():
    rng = np.random.default_rng(2)
    rows = [(0, 1, 3, 0, 1, 9, 1 + rng.normal(0, 0.5, 60)), (1, 2, 3, 0, 1, 9, rng.normal(0, 0.5, 60))]
    est = pooled_means(_cells(rows), CONFIG.z_thresholds, CONFIG.min_cell_count, CONFIG.prior_weight)
    assert est[0] > 0.8 and est[1] < 0.2


def test_deterministic_action_effect_needs_few_samples():
    rows = [(0, 1, 3, 0, 0, 1, [0.0] * 3), (0, 1, 3, 1, 0, 1, [-0.1] * 3)] + \
        [(i, 1, 4, 0, 0, i, list(np.random.default_rng(i).normal(0, 1, 3))) for i in range(2, 40)]
    est = pooled_means(_cells(rows), CONFIG.z_thresholds, CONFIG.min_cell_count, CONFIG.prior_weight)
    assert abs(est[0]) < 1e-9 and abs(est[1] + 0.1) < 1e-9
