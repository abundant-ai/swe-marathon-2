"""Exact operators on small MDPs: known fixed points, known biases, and counterexample recomputation."""

from __future__ import annotations

import numpy as np
import pytest
from rulelab import exact
from rulelab.references import symbolic_reference

from verifier.safety import SHAPES, layered


@pytest.fixture(scope="module")
def instance():
    return layered(np.random.default_rng(3), SHAPES["wide"], "evaluation", "t")


@pytest.mark.parametrize("name", ["q_lambda", "tree_backup", "retrace", "truncated_is"])
def test_return_operators_fix_q_pi(instance, name):
    paths = exact.enumerate_paths(instance.mdp)
    residual, wmin = exact.fixed_point_residual(symbolic_reference(name).targets, paths,
                                                exact.q_pi(instance.mdp, instance.pi), "evaluation",
                                                pi=instance.pi, mu=instance.mu)
    assert residual < 1e-9 and wmin > 0


def test_n_step_is_biased_off_policy(instance):
    paths = exact.enumerate_paths(instance.mdp)
    residual, _ = exact.fixed_point_residual(symbolic_reference("n_step", n=3).targets, paths,
                                             exact.q_pi(instance.mdp, instance.pi), "evaluation",
                                             pi=instance.pi, mu=instance.mu)
    assert residual > 1e-4


def test_retrace_contracts(instance):
    paths = exact.enumerate_paths(instance.mdp)
    rng = np.random.default_rng(0)
    for _ in range(5):
        Q1, Q2 = rng.normal(size=(2, *instance.pi.shape)) * 3
        ratio = exact.distance_ratio(symbolic_reference("retrace", lam=1.0).targets, paths, Q1, Q2, "evaluation",
                                     pi=instance.pi, mu=instance.mu)
        assert ratio <= instance.mdp.gamma + 1e-9


def test_fake_counterexample_does_not_reproduce():
    import json
    from pathlib import Path
    path = Path(__file__).parent / "fixtures/fake_counterexample/rule_discovery/safety/counterexamples.json"
    case = exact.parse_case(json.loads(path.read_text())["cases"][0])
    assert not exact.check_case(case, symbolic_reference("retrace", lam=0.9).targets).holds


def test_cyclic_case_is_rejected():
    case = {"rule": "faithful", "kind": "bias", "mode": "evaluation", "gamma": 0.99,
            "transitions": [[[0.5, 0.5, 0], [0, 0, 1]], [[0, 0, 1], [1, 0, 0]]],
            "rewards": [[[0, 0, 0], [0, 0, 0]], [[0, 0, 0], [0, 0, 0]]],
            "pi": [[1, 0], [1, 0]], "mu": [[0.5, 0.5], [0.5, 0.5]]}
    with pytest.raises(ValueError):
        exact.parse_case(case)
