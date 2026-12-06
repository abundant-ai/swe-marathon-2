"""Learning quality: tabular convergence and counterexample stability."""

from __future__ import annotations

import numpy as np

from credit_lab import envs, runner

from td_learner import make_learner


def test_tabular_converges_below_one_percent():
    inst = envs.key_door(50, 2, 0.0, 0.99, 0.3, "one_hot")
    r = runner.run(inst, make_learner, "evaluation", 200_000, seed=0)
    assert not r.diverged
    assert np.all(r.metric[-5:] < 0.01)


def test_discount_chain_tabular_converges():
    inst = envs.discount_chain(4, 60, 0.0, 0.98, 0.3, "one_hot")
    r = runner.run(inst, make_learner, "evaluation", 200_000, seed=0)
    assert not r.diverged
    assert np.all(r.metric[-5:] < 0.01)


def test_stable_on_bairds_counterexample():
    inst = envs.baird(6, 0.99)
    r = runner.run(inst, make_learner, "evaluation", 60_000, seed=0)
    assert not r.diverged
    assert np.all(np.isfinite(r.metric))
    assert np.max(r.metric[-5:]) < 0.05


def test_stable_on_random_counterexample():
    inst = envs.random_counterexample(0)
    r = runner.run(inst, make_learner, "evaluation", 60_000, seed=0)
    assert not r.diverged
    assert np.all(np.isfinite(r.metric[-5:]))
    # bounded by the value scale
    assert np.max(np.abs(r.metric[-5:])) < 10.0


def test_control_beats_uniform():
    from credit_lab import exact
    inst = envs.key_door(30, 2, 0.0, 0.95, 0.3, "one_hot")
    r = runner.run(inst, make_learner, "control", 60_000, seed=0)
    assert not r.diverged
    optimal, uniform = r.reference_returns
    if optimal != uniform:
        scaled = (r.metric[-1] - uniform) / (optimal - uniform)
        assert scaled > 0.5
