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


def test_outcome_selection_depends_on_time_only():
    """A step is compared only if its whole window precedes the shortest cut, in cut and ended episodes alike."""
    from td_learner.memory import WINDOW, eligible, future_hashes, window_for
    packets = np.arange(WINDOW + 10) % 3
    cut, ended = future_hashes(packets, terminated=False), future_hashes(np.r_[packets[:-1], -1], terminated=True)
    keep = eligible(np.arange(len(packets)), len(packets) - 1, WINDOW)
    assert keep.sum() == len(packets) - WINDOW and np.array_equal(cut[keep], ended[keep])
    assert window_for(None) == WINDOW and window_for(1000) == WINDOW and window_for(5) == 2 and window_for(9) == 4


def chain_episode(rng, gamma, q):
    """The counterexample of a time-dependent outcome filter: one action, cap of two transitions.

    States s=0, b=1, c=2, d=3, t=4. Resets are uniform on s, b, c. At s the reward is 1 and the
    episode ends with probability q, else it moves to t, which pays 0 and ends; b -> s, c -> d,
    d -> s pay 0. Then Q(d) = gamma, and the state after d is reached only at the cap.
    """
    state, states, rewards, discounts = int(rng.integers(3)), [], [], []
    states.append(state)
    for _ in range(2):
        if state == 0:
            end = rng.random() < q
            rewards.append(1.0); discounts.append(0.0 if end else gamma); state = 4
        elif state == 4:
            rewards.append(0.0); discounts.append(0.0)
        else:
            rewards.append(0.0); discounts.append(gamma); state = {1: 0, 2: 3, 3: 0}[state]
        if discounts[-1] == 0.0:
            states.append(5)
            break
        states.append(state)
    T = len(rewards)
    index = np.array(states, dtype=np.int32).reshape(T + 1, 1, 1)
    value = np.ones((T + 1, 1, 1))
    if discounts[-1] == 0.0:
        index[-1], value[-1] = 0, 0.0
    policy = np.ones((T + 1, 1))
    return Episode(index, value, policy, policy, np.zeros(T, dtype=np.int64), np.array(rewards), np.array(discounts))


def test_cut_and_ended_episodes_do_not_split_a_markov_state():
    """Late steps of ended episodes used to be compared while those of cut ones were dropped.

    That made a fully observed state look history dependent, and the final-only history after d
    fell into a state without data, valued 0 instead of gamma.
    """
    gamma, q = 0.9, 0.5
    learner = make_learner(EnvSpec(1, 6, 1, gamma, 0), "evaluation")
    rng = np.random.default_rng(0)
    for _ in range(30):
        learner.update([chain_episode(rng, gamma, q) for _ in range(400)])
    assert learner.model.size == len(learner.packet_ids)
    d = learner.q_values(np.array([[[3]]], dtype=np.int32), np.ones((1, 1, 1)))[0, 0]
    assert abs(d - gamma) < 0.02


def test_a_split_context_without_origins_hands_its_steps_to_a_fixed_extension():
    from td_learner.memory import _heirs, leaves
    parent, a, b, rare = np.uint64(7), np.uint64(11), np.uint64(12), np.uint64(13)
    hashes = np.array([[parent, a]] * 5 + [[parent, b]] * 3 + [[parent, rare]], dtype=np.uint64)
    plain = [(np.array([parent]), np.array([a, b]), np.empty(0, np.uint64), np.empty(0, np.uint64))]
    assert leaves(hashes, plain)[-1] == parent
    handed = [(np.array([parent]), np.array([a, b]), np.array([parent]), np.array([a]))]
    np.testing.assert_array_equal(leaves(hashes, handed), [a] * 5 + [b] * 3 + [a])
    counted = hashes[:8]  # the rare step is a final one, never an origin
    empty, heir = _heirs(counted[:, 0], counted[:, 1], np.array([parent]), np.array([a, b]))
    assert list(empty) == [parent] and list(heir) == [a]
    empty, heir = _heirs(hashes[:, 0], hashes[:, 1], np.array([parent]), np.array([a, b]))
    assert empty.size == 0  # the rare step counted: the context keeps a state of its own


def test_short_time_limit_still_compares_what_follows():
    """With a cap of four, a 32-step window would leave nothing to compare; half the cap does.

    Resets at A or B, then the shared packet X, then C (reward 1) or D (reward 0) to the cap.
    Only the run after X tells the two X histories apart.
    """
    gamma = 0.9
    learner = make_learner(EnvSpec(1, 5, 1, gamma, 0), "evaluation")
    rng = np.random.default_rng(1)
    policy = np.ones((5, 1))
    for _ in range(20):
        batch = []
        for _ in range(100):
            left = rng.random() < 0.5
            states = [0 if left else 1, 2, 3 if left else 4, 3 if left else 4, 3 if left else 4]
            rewards = [0.0, 0.0] + [1.0 if left else 0.0] * 2
            batch.append(Episode(np.array(states, dtype=np.int32).reshape(5, 1, 1), np.ones((5, 1, 1)), policy,
                                 policy, np.zeros(4, dtype=np.int64), np.array(rewards), np.full(4, gamma)))
        learner.update(batch)
    assert learner.window == 2 and learner.model.size == 6  # X is split by the run before it


def test_markov_counterexample_keeps_one_state_per_packet():
    """On a Markov problem with long runs, cut episodes and deterministic rewards, memory adds nothing."""
    instance = envs.two_state(gamma=0.995)
    learner = make_learner(runner.env_spec(instance, 3), "evaluation")
    rng = np.random.default_rng(3)
    for _ in range(40):
        learner.update(sample_episodes(instance, instance.behavior(), instance.target, 16, rng))
    assert learner.model.size == len(learner.packet_ids)
