"""Unit tests for the pure mathematics in ``td_learner.algorithm``."""

from __future__ import annotations

import numpy as np

from td_learner.algorithm import normal_equations_terms, retrace_coeff, trace_decay


def test_retrace_coeff_clips_large_ratios():
    assert retrace_coeff(0.9, 10.0, retrace=True) == 0.9
    assert retrace_coeff(0.9, 0.1, retrace=True) == 0.9 * 0.1
    assert retrace_coeff(0.9, 10.0, retrace=False) == 9.0


def test_trace_decay_matches_product():
    assert trace_decay(0.99, 0.9) == 0.99 * 0.9


def test_normal_equations_terms_structure():
    # single feature: trace = [1] at index 0, phi = [1] at index 2,
    # next = [1] at index 3, discount 0.5
    rows, cols, vals = normal_equations_terms(
        np.array([0], dtype=np.int64), np.array([1.0]),
        np.array([2], dtype=np.int32), np.array([1.0]),
        np.array([3], dtype=np.int32), np.array([1.0]),
        0.5,
    )
    got = {(int(r), int(c)): float(v) for r, c, v in zip(rows, cols, vals)}
    assert got[(0, 2)] == 1.0
    assert got[(0, 3)] == -0.5


def test_normal_equations_terms_no_next():
    rows, cols, vals = normal_equations_terms(
        np.array([1, 2], dtype=np.int64), np.array([0.5, 0.5]),
        np.array([1], dtype=np.int32), np.array([1.0]),
        np.array([], dtype=np.int32), np.array([]),
        0.9,
    )
    assert len(vals) == 2
