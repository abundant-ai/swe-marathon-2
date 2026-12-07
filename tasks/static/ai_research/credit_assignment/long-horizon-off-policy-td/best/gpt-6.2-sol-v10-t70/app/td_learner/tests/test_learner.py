"""Hand-computable episodes test both learning and the learner protocol."""

import pickle
from dataclasses import replace

import numpy as np
import pytest

from credit_lab import envs, exact, runner
from credit_lab.sampling import sample_episodes
from credit_lab.types import EnvSpec, Episode
from td_learner import make_learner


def trajectory(states, actions, rewards, discounts, target=(1.0, 0.0)):
    states = np.asarray(states, dtype=np.int32)
    return Episode(
        feature_index=(states[:, None, None] * 2 + np.arange(2, dtype=np.int32)[None, :, None]),
        feature_value=np.broadcast_to((states != 2)[:, None, None], (len(states), 2, 1)).astype(float),
        behavior_probs=np.tile([0.1, 0.9], (len(states), 1)),
        target_probs=None if target is None else np.tile(target, (len(states), 1)),
        actions=np.asarray(actions, dtype=np.int64),
        rewards=np.asarray(rewards, dtype=np.float64),
        discounts=np.asarray(discounts, dtype=np.float64),
    )


def test_stitches_truncated_off_policy_episodes_and_is_read_only():
    lead = trajectory([0, 1], [0], [0], [0.99])
    end = trajectory([1, 2], [0], [5], [0])
    distractor = trajectory([1, 2], [1], [-1], [0])
    learner = make_learner(EnvSpec(2, 6, 1, 0.99, 3), "evaluation")
    assert learner.update([lead]) is None
    np.testing.assert_array_equal(learner.q_values(lead.feature_index, lead.feature_value), 0)
    learner.update([end, distractor])
    payload = pickle.dumps(learner)
    observed = learner.q_values(lead.feature_index, lead.feature_value)
    np.testing.assert_allclose(observed, [[4.95, 0], [5, -1]])
    assert observed.dtype == np.float64
    assert pickle.dumps(learner) == payload

    repeated_index = np.array([[[0, 0, 2], [3, 0, 3]]], dtype=np.int32)
    repeated_value = np.array([[[2.0, -1.0, 0.25], [2.0, 0.0, -0.5]]])
    np.testing.assert_allclose(learner.q_values(repeated_index, repeated_value), [[6.2, -1.5]])
    assert pickle.dumps(learner) == payload
    restored = pickle.loads(payload)
    np.testing.assert_array_equal(restored.q_values(lead.feature_index, lead.feature_value), observed)
    restored.update([lead])
    learner.update([lead])
    np.testing.assert_array_equal(learner.theta, restored.theta)


def test_observes_all_action_features_not_just_the_logged_row():
    first = trajectory([0, 2], [0], [0], [0])
    second = trajectory([1, 2], [0], [4], [0])
    index = second.feature_index.copy()
    index[0, 0] = first.feature_index[0, 0]
    second = replace(second, feature_index=index)
    link = trajectory([0, 1], [1], [0], [0.99])
    link_index = link.feature_index.copy()
    link_index[1] = index[0]
    link = replace(link, feature_index=link_index)
    learner = make_learner(EnvSpec(2, 6, 1, 0.99, 0), "evaluation")
    learner.update([first, second, link])
    np.testing.assert_allclose(learner.q_values(link.feature_index, link.feature_value),
                               [[2, 3.96], [2, 0]])


def test_rare_terminal_payoff_is_not_diluted_before_denoising():
    plus = trajectory([0, 1], [0], [1], [0.99])
    minus = trajectory([0, 1], [0], [-1], [0.99])
    paid_low = trajectory([0, 2], [0], [1], [0])
    paid_high = trajectory([0, 2], [0], [3], [0])
    learner = make_learner(EnvSpec(2, 6, 1, 0.99, 91), "evaluation")
    learner.update([plus, minus] * 500 + [paid_low, paid_high] * 5)
    np.testing.assert_allclose(learner.q_values(plus.feature_index, plus.feature_value)[0],
                               [20.0 / 1010.0, 0.0])


def test_control_uses_its_previous_greedy_policy_then_improves():
    first = trajectory([0, 2], [0], [3], [0], None)
    second = trajectory([0, 1], [1], [0], [0.99], None)
    low = trajectory([1, 2], [0], [1], [0], None)
    high = trajectory([1, 2], [1], [5], [0], None)
    learner = make_learner(EnvSpec(2, 6, 1, 0.99, 1), "control")
    learner.update([first, second, low, high])
    np.testing.assert_allclose(learner.q_values(second.feature_index, second.feature_value),
                               [[3, 0.99], [1, 5]])
    learner.update([second])
    np.testing.assert_allclose(learner.q_values(second.feature_index, second.feature_value),
                               [[3, 4.95], [1, 5]])


@pytest.mark.parametrize("dimension", [4, 50_000])
def test_rank_deficient_duplicate_slot_fit(dimension):
    episode = trajectory([0, 2], [0], [7], [0])
    index = np.full((2, 2, 3), dimension - 2, dtype=np.int32)
    index[..., 2] = dimension - 1
    value = np.zeros((2, 2, 3))
    value[0, 0] = [2e-5, -1e-5, 3e-5]
    episode = replace(episode, feature_index=index, feature_value=value)
    learner = make_learner(EnvSpec(2, dimension, 3, 0.99, 3), "evaluation")
    learner.update([episode] * 16)
    learner.update([episode] * 16)
    assert np.all(np.isfinite(learner.theta))
    np.testing.assert_allclose(learner.q_values(index, value), [[7.0, 0.0], [0.0, 0.0]],
                               atol=2e-4, rtol=0)


def test_counterexample_projection_and_seed_independence():
    instance = envs.baird(scale=0.005)
    batch = sample_episodes(instance, instance.behavior(), instance.target, 16,
                            np.random.default_rng(61))
    first = make_learner(runner.env_spec(instance, 0), "evaluation")
    second = make_learner(runner.env_spec(instance, 1), "evaluation")
    first.update(batch)
    second.update(batch)
    features = instance.features
    result = first.q_values(features.index, features.value)
    np.testing.assert_array_equal(result, second.q_values(features.index, features.value))
    np.testing.assert_allclose(result, exact.q_pi(instance.mdp, instance.target, instance.gamma),
                               rtol=2e-4, atol=0)
