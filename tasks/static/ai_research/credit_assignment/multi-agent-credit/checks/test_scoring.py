"""The reward formula's per-case terms."""

from __future__ import annotations

import math

from verifier.config import load_config
from verifier.scoring import combine, control_term, curve_area, improvement_term

_, SC, _ = load_config()


def test_improvement_term_shape():
    assert improvement_term(0.5, 0.5, SC) == 0.5  # parity, no gain
    assert math.isclose(improvement_term(0.0625, 0.5, SC), 0.5 + 0.5 * 3 / 6)  # eightfold: 0.75
    assert improvement_term(2.0, 0.5, SC) == 0.0
    assert improvement_term(float("inf"), 0.5, SC) == 0.0
    assert improvement_term(1e-12, 0.5, SC) < 1.0


def test_trivial_predictor_earns_nothing():
    assert improvement_term(1.0, 3.0, SC) == 0.0  # zero credit, even when references are worse
    assert improvement_term(0.5, 3.0, SC) > 0.5


def test_control_term():
    assert control_term(5.0, 5.0, 10.0, 0.0, SC) == 0.5
    assert control_term(10.0, 5.0, 10.0, 0.0, SC) == 1.0
    assert control_term(0.0, 0.0, 10.0, 0.0, SC) == 0.0  # uniform policy
    assert control_term(10.0, 10.0, 10.0, 0.0, SC) == 1.0
    # parity tolerance scales with the uniform-to-optimal gap (1e-4 of 146 here), not a fixed 1e-4
    assert control_term(111.7150, 111.7176, 111.7176, -34.98, SC) == 1.0
    assert control_term(111.70, 111.7176, 111.7176, -34.98, SC) == 0.0


def test_curve_area_and_gate():
    assert curve_area([0.1, float("nan")], 10.0) == 5.05
    assert combine({k: 1.0 for k in SC.weights}, False, SC) == 0.0
    assert math.isclose(combine({k: 1.0 for k in SC.weights}, True, SC), 1.0)
