"""The learner satisfies the functional contract."""

from __future__ import annotations

import numpy as np
import pytest

from credit_lab import envs, runner
from credit_lab.sampling import sample_episodes
from credit_lab.types import sparse_dot

from td_learner import make_learner


@pytest.fixture()
def fixture_data():
    inst = envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")
    spec = runner.env_spec(inst, 0)
    rng = np.random.default_rng(0)
    batch = sample_episodes(inst, inst.behavior(), inst.target, 4, rng)
    return inst, spec, batch


def test_q_values_shape_and_dtype(fixture_data):
    inst, spec, batch = fixture_data
    learner = make_learner(spec, "evaluation")
    q = learner.q_values(inst.features.index, inst.features.value)
    assert q.shape == (inst.mdp.num_states, inst.mdp.num_actions)
    assert q.dtype == np.float64


def test_q_values_is_linear_in_features(fixture_data):
    inst, spec, batch = fixture_data
    learner = make_learner(spec, "evaluation")
    learner.update(batch)
    q = learner.q_values(inst.features.index, inst.features.value)
    expected = sparse_dot(inst.features.index, inst.features.value, learner.theta)
    assert np.allclose(q, expected, rtol=1e-9, atol=1e-9)


def test_q_values_does_not_change_values(fixture_data):
    inst, spec, batch = fixture_data
    learner = make_learner(spec, "evaluation")
    learner.update(batch)
    first = learner.q_values(inst.features.index, inst.features.value)
    learner.q_values(inst.features.index, inst.features.value)
    second = learner.q_values(inst.features.index, inst.features.value)
    assert np.array_equal(first, second)


def test_update_returns_none(fixture_data):
    _, spec, batch = fixture_data
    learner = make_learner(spec, "evaluation")
    assert learner.update(batch) is None


def test_leading_shapes(fixture_data):
    inst, spec, batch = fixture_data
    learner = make_learner(spec, "evaluation")
    # a single (A, k) row
    q = learner.q_values(inst.features.index[3], inst.features.value[3])
    assert q.shape == (inst.mdp.num_actions,)
    # a batch of states
    q2 = learner.q_values(inst.features.index[:5], inst.features.value[:5])
    assert q2.shape == (5, inst.mdp.num_actions)


def test_determinism(small_instance):
    spec = runner.env_spec(small_instance, 1)
    rng = np.random.default_rng(1)
    batch = sample_episodes(small_instance, small_instance.behavior(), small_instance.target, 4, rng)
    a = make_learner(spec, "evaluation")
    b = make_learner(spec, "evaluation")
    a.update(batch)
    b.update(batch)
    assert np.array_equal(a.theta, b.theta)


def test_control_mode_runs(small_instance):
    spec = runner.env_spec(small_instance, 0)
    learner = make_learner(spec, "control")
    r = runner.run(small_instance, make_learner, "control", 20_000, seed=0)
    assert not r.diverged
