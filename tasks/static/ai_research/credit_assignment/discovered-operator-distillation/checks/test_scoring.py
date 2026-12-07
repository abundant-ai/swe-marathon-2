"""Reward arithmetic."""

from __future__ import annotations

import math

from verifier.config import load_config
from verifier.scoring import (agreement_factor, area_ratio, combine, control_value, performance_value, r_squared,
                              safety_mode, theory)

import numpy as np

CFG, _, _ = load_config()


def test_performance_value():
    assert performance_value(math.inf, 0.5, CFG) == 0.0
    assert performance_value(0.55, 0.5, CFG) == 0.5
    assert math.isclose(performance_value(0.25, 0.5, CFG), 0.75)
    assert performance_value(0.7, 0.5, CFG) == 0.0


def test_ratios_and_r2():
    assert area_ratio(0.2, 0.4, CFG) < 1
    assert area_ratio(0.4, 0.2, CFG) == 1.0
    x = np.arange(10.0)
    assert r_squared(x, x) == 1.0 and r_squared(x, -x) == 0.0


def test_control_and_safety():
    assert control_value(0.9, 0.9, 1.0, CFG) == 0.5
    assert math.isclose(control_value(1.0, 0.9, 1.0, CFG), 1.0)
    assert safety_mode(10, 20, False, CFG) == 0.5
    assert safety_mode(10, 20, True, CFG) == 0.125


def test_theory_and_combine():
    assert theory(["complete", "gap"], agreement_factor(0, False)) == 0.75
    assert theory(["complete"], agreement_factor(1, False)) == 0.5
    assert theory(["complete"], agreement_factor(0, True)) == 0.0
    assert combine({k: 1.0 for k in CFG.weights}, True, CFG) == 1.0
    assert combine({k: 1.0 for k in CFG.weights}, False, CFG) == 0.0
