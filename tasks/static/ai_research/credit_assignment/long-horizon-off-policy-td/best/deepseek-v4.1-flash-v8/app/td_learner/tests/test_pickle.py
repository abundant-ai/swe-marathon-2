"""Pickling invariance required by the contract."""

from __future__ import annotations

import pickle

import numpy as np

from credit_lab import envs, runner
from credit_lab.sampling import sample_episodes

from td_learner import make_learner


def test_pickle_bytes_unchanged_by_q_values():
    inst = envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")
    spec = runner.env_spec(inst, 0)
    rng = np.random.default_rng(0)
    batch = sample_episodes(inst, inst.behavior(), inst.target, 4, rng)
    learner = make_learner(spec, "evaluation")
    learner.update(batch)
    before = pickle.dumps(learner)
    learner.q_values(inst.features.index, inst.features.value)
    after = pickle.dumps(learner)
    assert before == after


def test_picklable_and_resumes():
    inst = envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")
    spec = runner.env_spec(inst, 0)
    rng = np.random.default_rng(0)
    batches = [sample_episodes(inst, inst.behavior(), inst.target, 4, rng) for _ in range(3)]
    learner = make_learner(spec, "evaluation")
    learner.update(batches[0])
    blob = pickle.dumps(learner)
    restored = pickle.loads(blob)
    learner.update(batches[1])
    restored.update(batches[1])
    assert np.array_equal(learner.theta, restored.theta)


def test_values_match_after_pickle_roundtrip():
    inst = envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")
    spec = runner.env_spec(inst, 0)
    rng = np.random.default_rng(0)
    batch = sample_episodes(inst, inst.behavior(), inst.target, 4, rng)
    learner = make_learner(spec, "evaluation")
    learner.update(batch)
    restored = pickle.loads(pickle.dumps(learner))
    q1 = learner.q_values(inst.features.index, inst.features.value)
    q2 = restored.q_values(inst.features.index, inst.features.value)
    assert np.array_equal(q1, q2)
