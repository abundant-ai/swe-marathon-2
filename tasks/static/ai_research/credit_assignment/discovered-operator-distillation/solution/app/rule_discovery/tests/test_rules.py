"""Unit tests of the three rules: contract, recurrence, and the safety properties the paper proves."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from rulelab import envs, exact, sampling
from rulelab.learner import check_outputs
from rulelab.references import symbolic_reference

import rule_discovery
from rule_discovery import model, operators

SAFETY = Path(rule_discovery.__file__).with_name("safety")


@pytest.fixture(scope="module")
def batch():
    """A batch of 6 episodes of varied length with a random Q table."""
    inst = envs.key_door(length=20, n_distractors=2, noise=0.3, gamma=0.97, epsilon=0.4, seed=3)
    rng = np.random.default_rng(0)
    Q = rng.normal(size=(inst.mdp.num_states, inst.mdp.num_actions))
    episodes = sampling.sample_episodes(inst.mdp, inst.behavior(), 6, rng)
    return sampling.step_inputs(episodes, Q, inst.target, inst.behavior())


def test_learned_rule_has_enough_parameters():
    assert model.num_params() >= 1000
    assert rule_discovery.make_learned_rule().theta.size == model.num_params()


@pytest.mark.parametrize("make", [rule_discovery.make_learned_rule, rule_discovery.faithful_operator,
                                  rule_discovery.safe_operator])
def test_outputs_meet_contract(make, batch):
    rule = make()
    G, w = rule.targets(batch)
    check_outputs(G, w, batch)
    G2, w2 = rule.targets(batch)
    assert np.array_equal(G, G2) and np.array_equal(w, w2)


def test_prefix_does_not_matter(batch):
    """Changing step 0 leaves every later target unchanged."""
    rule = rule_discovery.make_learned_rule()
    arrays = batch.to_arrays()
    arrays["r"] = arrays["r"].copy()
    arrays["r"][:, 0] += 5.0
    changed = type(batch).from_arrays(arrays)
    G, _ = rule.targets(batch)
    G2, _ = rule.targets(changed)
    assert np.allclose(G[:, 1:], G2[:, 1:])


def test_unit_traces_give_the_symbolic_retrace_return(batch):
    """With c = lam * min(1, pi/mu) the recurrence equals the reference Retrace rule."""
    c = 0.9 * np.minimum(1.0, batch.pi / batch.mu)
    G = model.returns(batch, c)
    G_ref, _ = symbolic_reference("retrace", lam=0.9).targets(batch)
    assert np.allclose(G[batch.mask], G_ref[batch.mask])


def test_faithful_operator_tracks_learned_rule(batch):
    learned = rule_discovery.make_learned_rule().coefficients(batch)[batch.mask]
    expr = json.loads(operators.DISTILLED.read_text())
    assert expr["r2"] > 0.5
    G_l, _ = rule_discovery.make_learned_rule().targets(batch)
    G_f, _ = rule_discovery.faithful_operator().targets(batch)
    assert np.corrcoef(G_l[batch.mask], G_f[batch.mask])[0, 1] > 0.9
    assert learned.min() >= 0


def test_safe_operator_fixed_point_and_contraction():
    """Exact check on a small acyclic MDP with stochastic termination: Q^pi is fixed, the modulus is below gamma."""
    from rule_discovery.evaluate import small_instance
    mdp, pi, mu = small_instance(np.random.default_rng(1), gamma=0.99, end=0.2)
    paths = exact.enumerate_paths(mdp)
    rule = rule_discovery.safe_operator()
    residual, min_weight = exact.fixed_point_residual(rule.targets, paths, exact.q_pi(mdp, pi), "evaluation",
                                                      pi=pi, mu=mu)
    assert residual < 1e-9 and min_weight > 0
    rng = np.random.default_rng(2)
    for _ in range(5):
        Q, Q2 = rng.normal(size=(2, mdp.num_states, mdp.num_actions)) * 5
        assert exact.distance_ratio(rule.targets, paths, Q, Q2, "evaluation", pi=pi, mu=mu) <= mdp.gamma + 1e-9


def test_claim_and_counterexamples_parse():
    claim = json.loads((SAFETY / "claim.json").read_text())
    assert claim["regions"]
    cases = json.loads((SAFETY / "counterexamples.json").read_text())["cases"]
    for entry in cases:
        exact.parse_case(entry)
