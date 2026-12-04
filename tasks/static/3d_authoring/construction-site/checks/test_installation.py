"""Regression cases for the portable 3D observations and fixed site/installation shares."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from crossing_score import NATIVE, SITE_SHARE, VISUAL, combined, native_levels


def test_revision_works_in_flight_and_after_release() -> None:
    """Require reversible real tread at both poses even when the width UI and trusses work."""
    data = json.loads(Path(__file__).with_name("calibration-v5.json").read_text())[
        "oracle_native"
    ]
    assert native_levels(data) == dict.fromkeys(NATIVE, 1.0)
    for f in ("149", "221"):
        data["wide"][f]["tread"] = data["timeline"][f]["tread"]
    levels = native_levels(data)
    assert levels["width_deck"] == 0.0 and levels["width_fit"] == 1.0


def test_old_assignment_and_missing_camera() -> None:
    """Keep earned site credit and prevent a missing artist camera earning shot credit."""
    record = {"timeline": {}, "cameras": {"Lift overview": False, "Seat detail": False}}
    decisions = {k: {"quarters": 0} for k in VISUAL}
    decisions["overview"]["quarters"] = 4
    assert combined({"reward": 1.0}, record, decisions)["reward"] == SITE_SHARE
    assert SITE_SHARE + sum(NATIVE.values()) + sum(VISUAL.values()) == pytest.approx(1)


def test_broken_assessment_is_not_an_absent_installation() -> None:
    """Reject truncated trusted observations while treating a valid empty handoff as zero."""
    with pytest.raises(ValueError, match="timeline"):
        native_levels({"timeline": {"101": {}}})
    assert native_levels({"timeline": {}}) == dict.fromkeys(NATIVE, 0.0)


def test_bridge_stays_seated_for_every_closing_frame() -> None:
    """Lose seating and release credit if a single frame lifts off both banks."""
    record = json.loads(Path(__file__).with_name("calibration-v5.json").read_text())[
        "oracle_native"
    ]
    timeline = record["timeline"]
    record["measurement_version"] = 2
    for frame in range(197, 242):
        if str(frame) not in timeline:
            previous = max(int(key) for key in timeline if int(key) < frame)
            timeline[str(frame)] = deepcopy(timeline[str(previous)])
    assert native_levels(record)["seating"] == native_levels(record)["release"] == 1
    timeline["227"]["contacts"] = [False] * 4
    timeline["227"]["center"][2] += 0.8
    result = native_levels(record)
    assert result["seating"] == result["release"] == 0
    del timeline["227"]
    with pytest.raises(ValueError, match="timeline"):
        native_levels(record)
