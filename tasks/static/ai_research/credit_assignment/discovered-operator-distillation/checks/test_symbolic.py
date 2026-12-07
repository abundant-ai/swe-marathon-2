"""The expression language: parsing, limits, protected semantics, and the backward recurrence."""

from __future__ import annotations

import numpy as np
import pytest
from rulelab import envs, sampling
from rulelab.references import reference, symbolic_reference
from rulelab.symbolic import ExpressionError, Rule, count_nodes, evaluate, parse


def test_negative_literal_is_one_node():
    assert count_nodes(parse("-1.5", ["r"])) == 1
    assert count_nodes(parse("r - 1", ["r"])) == 3


def test_protected_operations():
    x = {"a": np.array([0.0, 1e-12, 2.0])}
    assert np.allclose(evaluate(parse("1 / a", ["a"]), x), [0.0, 0.0, 0.5])
    assert np.isfinite(evaluate(parse("log(a)", ["a"]), x)).all()
    assert np.isfinite(evaluate(parse("exp(a * 1000)", ["a"]), x)).all()


def test_limits_are_enforced():
    big = " + ".join(["r"] * 50)
    with pytest.raises(ExpressionError):
        Rule.parse(big, "1").validate()
    with pytest.raises(ExpressionError):
        Rule.parse("r + c0", "1", ["v"] * 5, ["c0"] * 5).validate()


def test_round_trip():
    rule = symbolic_reference("retrace", lam=0.9)
    assert Rule.from_json(rule.to_json()).to_dict() == rule.to_dict()


@pytest.mark.parametrize("name", ["q_lambda", "tree_backup", "retrace", "truncated_is", "vtrace", "n_step"])
def test_symbolic_matches_python(name):
    inst = envs.key_door(length=15, n_distractors=2, noise=0.5, gamma=0.97, epsilon=0.4, seed=1)
    rng = np.random.default_rng(0)
    Q = rng.normal(size=(inst.mdp.num_states, inst.mdp.num_actions))
    batch = sampling.sample_episodes(inst.mdp, inst.behavior(), 5, rng)
    steps = sampling.step_inputs(batch, Q, inst.target, inst.behavior())
    G1, w1 = reference(name).targets(steps)
    G2, w2 = symbolic_reference(name).targets(steps)
    assert np.allclose(G1[steps.mask], G2[steps.mask], atol=1e-10)
    assert np.allclose(w1[steps.mask], w2[steps.mask])
