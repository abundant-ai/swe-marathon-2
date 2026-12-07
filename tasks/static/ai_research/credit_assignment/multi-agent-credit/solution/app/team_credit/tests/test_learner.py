"""The learner on small public instances: contract behavior and convergence."""

from __future__ import annotations

import pickle

import numpy as np

from coop_lab.instances import public_instance
from coop_lab.runner import make_probes, measure, run_control, run_evaluation
from team_credit import make_learner


def test_exact_on_deterministic_relay():
    inst = public_instance("relay-short")
    probes = make_probes(inst, seed=0, windows=64)
    learner = make_learner(inst.spec, "evaluation")
    out = run_evaluation(learner, inst, 20_000, (20_000,), probes, seed=1)[-1]
    assert out["shapley_error"] < 1e-8 and out["counterfactual_error"] < 1e-8 and out["value_error"] < 1e-6


def test_converges_on_stochastic_game():
    inst = public_instance("coalition-complements")
    probes = make_probes(inst, seed=0, windows=64)
    out = run_evaluation(make_learner(inst.spec, "evaluation"), inst, 40_000, (5_000, 40_000), probes, seed=2)
    assert out[-1]["shapley_error"] < out[0]["shapley_error"]
    assert out[-1]["shapley_error"] < 0.01


def test_queries_are_pure_and_prefix_only():
    inst = public_instance("partial-tiger")
    probes = make_probes(inst, seed=0, windows=16)
    learner = make_learner(inst.spec, "evaluation")
    run_evaluation(learner, inst, 5_000, (5_000,), probes, seed=3)
    before = pickle.dumps(learner)
    first = [learner.credit(ep, "shapley") for ep in probes.episodes]
    measure(learner, probes)
    assert pickle.dumps(learner) == before
    ep = probes.episodes[0]
    cut = 2
    other = type(ep)(states=ep.states.copy(), observations=ep.observations.copy(), actions=ep.actions.copy(),
                     behavior_probs=ep.behavior_probs, target_probs=ep.target_probs, rewards=ep.rewards + 1.0,
                     discounts=ep.discounts)
    other.actions[cut + 1:] = (other.actions[cut + 1:] + 1) % inst.spec.num_actions
    assert np.array_equal(learner.credit(other, "shapley")[:cut + 1], first[0][:cut + 1])


def test_policy_is_decentralized_and_improves():
    inst = public_instance("climb-small")
    learner = make_learner(inst.spec, "control")
    out = run_control(learner, inst, 10_000, (10_000,), seed=4)
    assert out[-1]["normalized"] > 0.9
    obs = inst.features.observations[:, 0, :].copy()
    base = learner.policy(obs)
    obs[1] = inst.features.observations[1, 3]
    assert np.array_equal(learner.policy(obs)[0], base[0])
