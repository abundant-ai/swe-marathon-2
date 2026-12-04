"""Boundary behaviour of the reward formula."""

from __future__ import annotations

import math

import pytest
from verifier.scoring import (
    Reference,
    final_reward,
    normalised,
    panel_score,
    stream_score,
)

BOTH = Reference(0.2, 0.8, 0.1, 0.9)
PLASTICITY_ONLY = Reference(0.5, 0.9, None, None)


def test_normalised_is_clipped_between_floor_and_ceiling() -> None:
    """A value at or below the floor earns 0 and one at or above the ceiling earns 1."""
    assert normalised(0.1, 0.2, 0.8) == 0.0
    assert normalised(0.95, 0.2, 0.8) == 1.0
    assert normalised(0.5, 0.2, 0.8) == pytest.approx(0.5)


def test_normalised_rejects_a_ceiling_at_or_below_the_floor() -> None:
    """Degenerate references are an authoring error, not a learner score."""
    with pytest.raises(ValueError):
        normalised(0.5, 0.8, 0.8)


def test_compatible_stream_is_scored_on_the_raw_geometric_mean() -> None:
    """The score places sqrt(plasticity x retention) between floors and ceilings."""
    floor, ceiling = math.sqrt(0.2 * 0.1), math.sqrt(0.8 * 0.9)
    assert stream_score([0.2], [0.1], BOTH, failed=False)["score"] == 0.0
    assert stream_score([0.8], [0.9], BOTH, failed=False)["score"] == pytest.approx(1.0)
    assert stream_score([0.9], [0.99], BOTH, failed=False)["score"] == 1.0
    assert stream_score([0.5], [0.5], BOTH, failed=False)["score"] == pytest.approx(
        (0.5 - floor) / (ceiling - floor)
    )
    # Plasticity above its ceiling makes up for retention below its own.
    assert stream_score([0.9], [0.8], BOTH, failed=False)["score"] == pytest.approx(1.0)
    # Accuracy of zero on either measurement scores zero.
    assert stream_score([0.9], [0.0], BOTH, failed=False)["score"] == 0.0


def test_contradictory_stream_scores_plasticity_alone() -> None:
    """A stream without a retention term is scored on plasticity only."""
    assert stream_score([0.7], [], PLASTICITY_ONLY, failed=False)[
        "score"
    ] == pytest.approx(0.5)


def test_failed_stream_scores_zero() -> None:
    """A stream that broke its contract scores 0 whatever was measured."""
    assert stream_score([0.8], [0.9], BOTH, failed=True)["score"] == 0.0


def test_raw_values_ignore_the_anchors() -> None:
    """The raw fields hold the measurements before any anchor is applied."""
    both = stream_score([0.8, 0.4], [0.3], BOTH, failed=False)
    assert both["raw_plasticity"] == pytest.approx(0.6)
    assert both["raw_retention"] == pytest.approx(0.3)
    assert both["raw_score"] == pytest.approx((0.6 * 0.3) ** 0.5)
    alone = stream_score([0.7], [], PLASTICITY_ONLY, failed=False)
    assert alone["raw_retention"] is None and alone["raw_score"] == pytest.approx(0.7)
    assert stream_score([0.8], [0.9], BOTH, failed=True)["raw_score"] == 0.0


def test_panel_is_a_geometric_mean_over_kinds() -> None:
    """Kinds combine geometrically and streams within a kind arithmetically."""
    kinds = {"a": "x", "b": "x", "c": "y"}
    assert panel_score({"a": 1.0, "b": 0.0, "c": 0.5}, kinds) == pytest.approx(
        math.sqrt(0.25)
    )


def test_one_failed_kind_zeroes_the_panel() -> None:
    """A learner that fails every stream of one kind scores 0 overall."""
    assert panel_score({"a": 1.0, "c": 0.0}, {"a": "x", "c": "y"}) == 0.0


def test_missing_stream_keeps_the_denominator() -> None:
    """A stream without a score counts as 0 in its kind's mean."""
    assert panel_score(
        {"a": 1.0, "c": 1.0}, {"a": "x", "b": "x", "c": "y"}
    ) == pytest.approx(math.sqrt(0.5))


def test_reward_gate_and_development_record() -> None:
    """The gate zeroes the reward; a missing record costs at most a tenth."""
    assert final_reward(False, 1.0, 1.0) == 0.0
    assert final_reward(True, 0.5, 1.0) == pytest.approx(0.5)
    assert final_reward(True, 0.5, 0.0) == pytest.approx(0.45)
    assert final_reward(True, 0.0, 1.0) == 0.0
