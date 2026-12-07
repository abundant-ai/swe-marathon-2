from dataclasses import replace
import pickle

import numpy as np
import pytest
from scipy import sparse

from credit_lab import envs, exact, runner
from credit_lab.sampling import sample_episodes
from credit_lab.types import EnvSpec, Episode
from td_learner import make_learner
from td_learner.model import firm_threshold
from td_learner.planning import plan
from td_learner.projection import fit


def two_steps() -> list[Episode]:
    policy = np.ones((2, 1))
    return [
        Episode(np.array([[[0]], [[1]]], dtype=np.int32), np.ones((2, 1, 1)),
                policy, policy, np.zeros(1, dtype=np.int64), np.array([2.0]), np.array([0.95])),
        Episode(np.array([[[1]], [[2]]], dtype=np.int32), np.array([[[1.0]], [[0.0]]]),
                policy, policy, np.zeros(1, dtype=np.int64), np.array([4.0]), np.zeros(1)),
    ]


@pytest.mark.parametrize("mode", ["evaluation", "control"])
def test_truncation_bootstraps_across_episodes(mode):
    learner = make_learner(EnvSpec(1, 3, 1, 0.95, 0), mode)
    batch = two_steps()
    if mode == "control":
        batch = [replace(episode, target_probs=None) for episode in batch]
    assert learner.update([]) is None
    assert learner.update(batch[:1]) is None
    np.testing.assert_allclose(learner.q_values(batch[0].feature_index, batch[0].feature_value),
                               [[2.0], [0.0]])
    assert learner.update(batch[1:]) is None
    np.testing.assert_allclose(learner.q_values(batch[0].feature_index, batch[0].feature_value),
                               [[5.8], [4.0]], atol=1e-12)
    assert learner.q_values(batch[1].feature_index, batch[1].feature_value)[-1, 0] == 0.0


def test_pickle_pure_linear_readout_seed_independence():
    instance = envs.key_door(20, 2, 0.1, 0.99, 0.6, "random", random_dim=4)
    spec = runner.env_spec(instance, 7)
    first = make_learner(spec, "evaluation")
    second = make_learner(replace(spec, seed=99), "evaluation")
    batches = [sample_episodes(instance, instance.behavior(), instance.target, 16,
                               np.random.default_rng(seed)) for seed in (11, 29, 71)]
    original = pickle.dumps(batches)
    for batch in batches:
        for learner in (first, second):
            learner.update(batch)
        before = pickle.dumps(first)
        first.q_values(instance.features.index, instance.features.value)
        query = first.q_values(instance.features.index[None, :2], instance.features.value[None, :2])
        assert pickle.dumps(first) == before
        assert query.dtype == np.float64 and query.shape == (1, 2, 4)
        np.testing.assert_allclose(query, np.sum(first.theta[instance.features.index[None, :2]]
                                                 * instance.features.value[None, :2], axis=-1))
        np.testing.assert_array_equal(first.theta, second.theta)
    restored = pickle.loads(pickle.dumps(first))
    assert pickle.dumps(batches) == original
    for learner in (first, restored):
        learner.update(batches[0])
    np.testing.assert_array_equal(first.theta, restored.theta)


def test_model_uses_target_action_not_recorded_followup():
    index = np.arange(6, dtype=np.int32).reshape(3, 2, 1)
    feature = np.ones((3, 2, 1))
    feature[-1] = 0.0
    target = np.tile([1.0, 0.0], (3, 1))
    behavior = np.tile([0.25, 0.75], (3, 1))
    episode = Episode(index, feature, behavior, target, np.array([1, 0]), np.array([1.0, 5.0]),
                      np.array([0.99, 0.0]))
    second = replace(episode, actions=np.array([0, 1]), rewards=np.array([2.0, -3.0]))
    learner = make_learner(EnvSpec(2, 6, 1, 0.99, 0), "evaluation")
    learner.update([episode, second])
    np.testing.assert_allclose(learner.q_values(index, feature), [[6.95, 5.95], [5.0, -3.0], [0, 0]])


def test_deterministic_long_delay_no_importance_cuts():
    instance = envs.discount_chain(2, 150, 0.0, 0.995, 0.6, "one_hot")
    learner = make_learner(runner.env_spec(instance, 99), "evaluation")
    batch = sample_episodes(instance, instance.behavior(), instance.target, 16, np.random.default_rng(8))
    learner.update(batch)
    target = exact.q_pi(instance.mdp, instance.target, instance.gamma)
    predicted = learner.q_values(instance.features.index, instance.features.value)
    coordinates = learner.model.index.reshape(-1, 1)[learner.model.count > 0, 0]
    observed = np.isin(instance.features.index[..., 0], coordinates) & (instance.features.value[..., 0] != 0)
    assert min(abs(predicted[0])) > 0.4
    np.testing.assert_allclose(predicted[observed], target[observed], atol=1e-12)


def test_counterexample_baird_with_scaled_features():
    instance = envs.baird(6, 0.999, scale=17.0)
    result = runner.run(instance, make_learner, "evaluation", step_budget=8000, seed=9)
    assert not result.diverged
    assert np.max(result.metric[-5:]) < 1e-6


def test_projection_sums_duplicate_slots_and_handles_rank_deficiency():
    index = np.array([[0, 0, 1], [0, 1, 1], [2, 2, 2]], dtype=np.int32)
    feature = np.array([[1, 1, 4], [1, 1, 1], [4, -4, 0]], dtype=float)
    weights = np.array([3.0, 1.0, 2.0])
    labels = np.array([3.0, 7.0, 18.0])
    design = np.array([[2, 4, 0], [1, 2, 0], [0, 0, 0]], dtype=float)
    diagonal = np.einsum("i,ij,ij->j", weights / weights.sum(), design, design)
    ridge = 1e-8 * diagonal.mean()
    expected = np.linalg.solve(design.T @ (weights[:, None] / weights.sum() * design) + ridge * np.eye(3),
                               design.T @ (weights / weights.sum() * labels))
    np.testing.assert_allclose(fit(index, feature, weights, labels, np.zeros(3)), expected, atol=1e-8)


def test_sparse_iterative_projection_matches_direct_in_readout_space():
    """Several capped solves track the direct readout on an ill-conditioned system."""
    rng = np.random.default_rng(114)
    index = rng.integers(0, 1300, (200, 4), dtype=np.int32)
    feature = rng.normal(size=index.shape)
    weights = rng.random(200) + 0.05
    labels = rng.normal(size=200)
    theta = np.zeros(1300)
    for _ in range(5):
        theta = fit(index, feature, weights, labels, theta)
    design = np.zeros((len(labels), theta.size))
    np.add.at(design, (np.arange(len(labels))[:, None], index), feature)
    root = np.sqrt(weights / weights.sum())
    weighted = root[:, None] * design
    kernel = weighted @ weighted.T
    ridge = 1e-8 * np.trace(kernel) / theta.size
    expected = (kernel @ np.linalg.solve(kernel + ridge * np.eye(len(labels)), root * labels)) / root
    predicted = np.sum(theta[index] * feature, axis=1)
    np.testing.assert_allclose(predicted, expected, rtol=0, atol=2e-5)


def test_fallback_planner_solves_large_dense_kernel_in_value_space():
    """All rows see the average state value, exceeding the direct-solve bandwidth guard."""
    size = 300
    continuation = sparse.csr_matrix(np.full((size, size), 0.97 / size))
    reward = np.linspace(-2.0, 3.0, size)[:, None]
    value = np.empty(0)
    for _ in range(20):
        value, labels = plan(reward, continuation, np.ones_like(reward), value)
    expected = reward.ravel() + 0.97 * reward.mean() / 0.03
    np.testing.assert_allclose(value, expected, atol=1e-8)
    np.testing.assert_allclose(labels.ravel(), expected, atol=1e-8)


def test_firm_threshold_keeps_large_signed_signals():
    averages = np.array([-4.0, -1.5, -0.5, 0.0, 0.5, 1.5, 4.0])
    np.testing.assert_array_equal(firm_threshold(averages, np.ones_like(averages)),
                                  [-4.0, -1.0, 0.0, 0.0, 0.0, 1.0, 4.0])


def test_sparse_terminal_payoff_survives_a_mixed_observation():
    index = np.zeros((52, 1, 1), dtype=np.int32)
    feature = np.ones(index.shape)
    feature[-1] = 0.0
    policy = np.ones((52, 1))
    episodes = [Episode(index, feature, policy, policy, np.zeros(51, dtype=np.int64),
                        np.array([1.0, -1.0] * 25 + [1.0]), np.array([0.95] * 50 + [0.0]))] * 20
    learner = make_learner(EnvSpec(1, 1, 1, 0.95, 0), "evaluation")
    learner.update(episodes)
    expected = (1.0 / 51.0) / (1 - 0.95 * 50 / 51)
    np.testing.assert_allclose(learner.q_values(index[:1], feature[:1]), [[expected]], atol=1e-12)


def test_reward_test_ignores_rounding_in_deterministic_rewards():
    from td_learner.memory import _reward_test
    rng = np.random.default_rng(0)
    child = rng.integers(0, 5, 2000).astype(np.uint64)
    reward = np.full(2000, -0.41)  # sums of equal values differ by rounding only
    kept = _reward_test(np.zeros(2000, dtype=np.uint64), child, np.zeros(2000, dtype=np.int64), reward, 1e-4)
    assert kept.size == 0
    reward[child == 0] = 1.0  # a real difference with zero noise is still found
    kept = _reward_test(np.zeros(2000, dtype=np.uint64), child, np.zeros(2000, dtype=np.int64), reward, 1e-4)
    assert kept.size == 1


def test_time_limit_censors_by_time_only():
    from td_learner.memory import CENSORED, WINDOW, future_hashes
    packets = np.arange(WINDOW + 10) % 3
    cut, ended = future_hashes(packets, truncated=True), future_hashes(packets, truncated=False)
    late = np.arange(len(packets)) + WINDOW > len(packets) - 1
    assert np.all(cut[late] == CENSORED) and not np.any(cut[~late] == CENSORED)
    assert np.array_equal(cut[~late], ended[~late]) and not np.any(ended == CENSORED)


def test_markov_counterexample_keeps_one_state_per_packet():
    """On a Markov problem with long runs, cut episodes and deterministic rewards, memory adds nothing."""
    instance = envs.two_state(gamma=0.995)
    learner = make_learner(runner.env_spec(instance, 3), "evaluation")
    rng = np.random.default_rng(3)
    for _ in range(40):
        learner.update(sample_episodes(instance, instance.behavior(), instance.target, 16, rng))
    assert learner.model.size == len(learner.packet_ids)
