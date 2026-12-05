"""Exact solvers agree with Bellman equations and with Monte Carlo returns."""

from __future__ import annotations

import numpy as np
import pytest
from credit_lab import envs, exact, sampling
from credit_lab.mdp import Instance


def small_instances() -> list[Instance]:
    """Instances small enough for brute-force cross-checks."""
    return [envs.key_door(8, 2, 0.3, 0.95, 0.4, "one_hot"),
            envs.umbrella(6, 1, 0.5, 0.9, 0.3, "tile", seed=1),
            envs.discount_chain(3, 7, 0.0, 0.9, 0.3, "one_hot"),
            envs.sparse_random(20, 3, feature="random", random_dim=8, horizon=60, seed=2),
            envs.baird(), envs.two_state(), envs.kolter(), envs.random_counterexample(1)]


def bellman_residual(inst: Instance, q: np.ndarray, policy: np.ndarray) -> float:
    """Max |Q - (R + gamma P pi Q)| over non-terminal pairs, by explicit loops."""
    mdp = inst.mdp
    worst = 0.0
    for s in np.flatnonzero(~mdp.terminal):
        for a in range(mdp.num_actions):
            nxt = mdp.successors[s, a]
            backup = mdp.reward_mean[s, a] + inst.gamma * np.sum(
                mdp.probs[s, a] * np.where(mdp.terminal[nxt], 0.0, (policy[nxt] * q[nxt]).sum(1)))
            worst = max(worst, abs(q[s, a] - backup))
    return worst


@pytest.mark.parametrize("inst", small_instances(), ids=lambda i: i.name)
def test_q_pi_satisfies_bellman_equation(inst: Instance) -> None:
    """Exact Q^pi is a fixed point of the target policy's Bellman operator."""
    q = exact.q_pi(inst.mdp, inst.target, inst.gamma)
    assert bellman_residual(inst, q, inst.target) < 1e-8


@pytest.mark.parametrize("inst", small_instances(), ids=lambda i: i.name)
def test_q_star_satisfies_optimality_equation(inst: Instance) -> None:
    """Exact Q* is a fixed point of its own greedy Bellman operator."""
    q = exact.q_star(inst.mdp, inst.gamma)
    assert bellman_residual(inst, q, exact.greedy(q)) < 1e-8


def test_q_pi_matches_monte_carlo() -> None:
    """Average discounted returns from sampled episodes match Q^pi at the start."""
    inst = envs.key_door(6, 1, 0.5, 0.9, 0.0, "one_hot")
    q = exact.q_pi(inst.mdp, inst.target, inst.gamma)
    rng = np.random.default_rng(0)
    eps = sampling.sample_episodes(inst, inst.target, inst.target, 20_000, rng)
    returns = np.array([np.sum(e.rewards * np.concatenate([[1.0], np.cumprod(e.discounts[:-1])])) for e in eps])
    v_start = float(inst.target[0] @ q[0])
    assert abs(returns.mean() - v_start) < 4 * returns.std() / np.sqrt(len(returns))


def test_occupancy_matches_sampled_visits() -> None:
    """d_mu equals the empirical state-action visit frequencies of the sampler."""
    inst = envs.umbrella(5, 1, 0.0, 0.9, 0.5, "one_hot")
    weights = exact.occupancy(inst.mdp, inst.behavior(), inst.horizon)
    assert np.isclose(weights.sum(), 1.0)
    rng = np.random.default_rng(1)
    eps = sampling.sample_episodes(inst, inst.behavior(), inst.target, 5_000, rng)
    counts = np.zeros_like(weights)
    for e in eps:
        states = e.feature_index[: e.length, 0, 0]
        np.add.at(counts, (states, e.actions), 1.0)
    assert np.abs(counts / counts.sum() - weights).max() < 0.01


def test_best_fit_is_exact_for_one_hot_and_beats_perturbations() -> None:
    """theta-bar reproduces Q^pi with one-hot features and is a minimizer otherwise."""
    tabular = envs.key_door(10, 2, 0.0, 0.95, 0.3, "one_hot")
    assert exact.evaluation_truth(tabular).best_error < 1e-8
    inst = envs.key_door(10, 2, 0.0, 0.95, 0.3, "aliased", seed=3, alias_fraction=0.5)
    truth = exact.evaluation_truth(inst)
    theta = exact.best_fit(inst.features, truth.weights, truth.q)
    phi = inst.features.dense()
    rng = np.random.default_rng(0)
    for _ in range(20):
        moved = (phi @ (theta + 0.01 * rng.standard_normal(theta.shape))).reshape(truth.q.shape)
        assert exact.weighted_norm(moved - truth.q, truth.weights) >= truth.best_error - 1e-12


def test_excess_error_is_zero_at_truth_and_inf_when_not_finite() -> None:
    """The metric is zero for Q^pi itself and infinite for non-finite estimates."""
    inst = envs.discount_chain(3, 5, 0.0, 0.9, 0.3, "one_hot")
    truth = exact.evaluation_truth(inst)
    assert abs(exact.excess_error(truth.q, truth)) < 1e-8
    assert exact.excess_error(np.full_like(truth.q, np.nan), truth) == float("inf")
