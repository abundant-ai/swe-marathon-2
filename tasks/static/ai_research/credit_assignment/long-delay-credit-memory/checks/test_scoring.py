"""Reward arithmetic at its boundaries."""

from __future__ import annotations

import math

import pytest

from verifier import config, diagnosis, scoring
from verifier.contracts import RunOutcome

SC = config.load().scoring
RUNGS = SC.rungs


def solved_up_to(k: int) -> list[tuple[int, bool]]:
    return [(c, i < k) for i, c in enumerate(RUNGS)]


def test_weights_sum_to_one():
    assert math.isclose(sum(SC.weights.values()), 1.0)


def test_frontier_needs_every_lower_rung():
    assert scoring.frontier([(100, False), (250, True)]) == 0
    assert scoring.frontier(solved_up_to(3)) == 500
    assert scoring.frontier([(100, True), (250, False), (500, True)]) == 100


@pytest.mark.parametrize("f_ref", [0, 50, 100, 250])
def test_row_score_is_zero_with_nothing_solved_and_one_with_everything(f_ref):
    assert scoring.row_score(solved_up_to(0), f_ref, SC)["score"] == 0.0
    assert scoring.row_score(solved_up_to(5), f_ref, SC)["score"] == pytest.approx(1.0)


def test_row_score_matching_the_reference_earns_only_the_fraction():
    out = scoring.row_score(solved_up_to(2), 250, SC)
    assert out["log_term"] == 0.0 and out["score"] == pytest.approx(0.5 * 2 / 5)


def test_row_score_floors_the_reference_frontier():
    out = scoring.row_score(solved_up_to(1), 0, SC)
    assert out["reference_frontier"] == 50
    assert out["log_term"] == pytest.approx(math.log2(2) / math.log2(40))


def test_row_score_with_reference_at_the_top():
    assert scoring.row_score(solved_up_to(5), 2000, SC)["score"] == 1.0
    assert scoring.row_score(solved_up_to(2), 2000, SC)["score"] == pytest.approx(0.4)


def test_reward_gate_and_clipping():
    full = {k: 1.0 for k in SC.weights}
    assert scoring.reward(True, full, SC) == pytest.approx(1.0)
    assert scoring.reward(False, full, SC) == 0.0
    assert scoring.reward(True, {k: 5.0 for k in SC.weights}, SC) == pytest.approx(1.0)
    assert scoring.reward(True, {k: -1.0 for k in SC.weights}, SC) == 0.0


def test_value_accuracy():
    def run(gap):
        o = RunOutcome("x", 0, "ok")
        o.normalized_return = 1.0
        o.metrics.update(value_gap=gap, exact_gap=1.0)
        return o
    assert scoring.value_accuracy([run(1.0)]) == 1.0
    assert scoring.value_accuracy([run(0.5), run(0.6), run(3.0)]) == pytest.approx(0.6)
    assert scoring.value_accuracy([run(float("nan"))]) == 0.0
    assert scoring.value_accuracy([run(5.0)]) == 0.0


def test_theory_and_report_values():
    assert scoring.theory_value({"a": "complete", "b": "gap", "c": "missing"}) == pytest.approx(0.5)
    assert scoring.report_value({"a": "strong", "b": "partial", "c": "weak", "d": "missing"}) == pytest.approx(0.375)


def test_agreement_factor():
    assert scoring.agreement_factor(False, None, SC) == 1.0
    assert scoring.agreement_factor(True, 0.0, SC) == 0.5
    assert scoring.agreement_factor(True, 1.0, SC) == 0.0
    assert scoring.agreement_factor(False, 0.25, SC) == 1.0


def test_twin_labels():
    assert diagnosis.label(True, False) == "credit"
    assert diagnosis.label(False, True) == "memory"
    assert diagnosis.label(False, False) == "both"
    assert diagnosis.label(True, True) == "interaction"
