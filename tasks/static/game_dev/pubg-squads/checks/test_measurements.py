"""Regression controls for the private scorer; these inputs are never submitted as oracles."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
from verifier.checks.test_zone import (
    Circle,
    ZoneFrame,
    check_motion,
    check_schedule,
    expected_radius,
)
from verifier.scoring import CheckResult, grade, load_rubric, unplayable

ROOT = Path(__file__).resolve().parents[1]
GROUPS = load_rubric(ROOT / "tests/rubric.json")


def test_fixed_denominator(tmp_path: Path) -> None:
    """Check the reward endpoints and require retained evidence for every award.

    Args:
        tmp_path: Private directory containing this test's one retained capture.
    """
    (tmp_path / "capture").write_bytes(b"observed in this attempt")
    (tmp_path / "empty").touch()
    (tmp_path / "alias").symlink_to(tmp_path / "capture")
    empty = unplayable(GROUPS, "No project in the transferred submission.")
    assert grade(GROUPS, empty, evidence_root=tmp_path) == 0
    complete = tuple(
        CheckResult(row.check, "passed", "Measured in running clients.", ("capture",))
        for row in empty
    )
    assert grade(GROUPS, complete, evidence_root=tmp_path) == 1
    reduced = (empty[0], *complete[1:])
    assert grade(GROUPS, reduced, evidence_root=tmp_path) == 1 - Fraction(
        GROUPS[0].weight, 100 * len(GROUPS[0].checks)
    )
    for invalid in (
        complete[1:],
        (*complete, complete[0]),
        (replace(complete[0], evidence=()), *complete[1:]),
    ):
        with pytest.raises(ValueError):
            grade(GROUPS, invalid, evidence_root=tmp_path)
    for handle in (
        "unrecorded",
        "empty",
        "alias",
        str(tmp_path / "capture"),
        "../capture",
    ):
        unsupported = replace(complete[0], evidence=(handle,))
        with pytest.raises(ValueError, match="Invalid evidence"):
            grade(GROUPS, (unsupported, *complete[1:]), evidence_root=tmp_path)


def test_zone_requires_moving_nested_circles_in_both_views() -> None:
    """Distinguish an actual measured timeline from endpoints, a drifting hold and one stale client."""
    # Independent analytic fixture: start and destination centres move 3 m east per phase.
    radii = [400, 300, 205, 120, 50, 0]
    frames = []
    start = 0
    for phase, (hold, shrink) in enumerate(
        ((60, 30), (50, 25), (40, 20), (30, 15), (20, 10))
    ):
        for offset in (
            0,
            hold / 2,
            hold,
            hold + shrink / 4,
            hold + shrink / 2,
            hold + 3 * shrink / 4,
        ):
            progress = max(0, offset - hold) / shrink
            radius = radii[phase] * (1 - progress) + radii[phase + 1] * progress
            circle = Circle(3 * (phase + progress), 0, radius)
            frames.append(
                ZoneFrame(
                    start + offset,
                    circle,
                    circle,
                    Circle(3 * (phase + 1), 0, radii[phase + 1]),
                )
            )
        start += hold + shrink
    final = Circle(15, 0, 0)
    frames.append(ZoneFrame(300, final, final, final))
    seq = tuple(frames)
    assert check_motion(seq)
    assert not check_schedule(seq[::2])
    assert not check_schedule((seq[0], *seq))
    broken = list(seq)
    broken[3] = replace(broken[3], b=seq[0].b)
    assert not check_schedule(tuple(broken))
    broken[3] = replace(seq[3], a=replace(seq[3].a, x=55), b=replace(seq[3].b, x=55))
    assert not check_motion(tuple(broken))
    broken[3] = replace(seq[3], destination=replace(seq[3].destination, y=100))
    assert not check_motion(tuple(broken))
    assert expected_radius(75) == 350
    assert expected_radius(900) == 0
    with pytest.raises(ValueError):
        expected_radius(float("nan"))


def test_short_airborne_separation_and_obstructed_source() -> None:
    """A small vertical offset can cross the boundary, even with a rounded distance label."""
    from verifier.application.range_probe import airborne_geometry

    player = {"own": True, "foot": [200, 0, 8], "velocity": [0, 0, 4]}
    source = {"object": "bag", "ground": [0, 0, 0], "foot_cm": 200, "obstructed": False}
    state = {"pawns": [player], "nearby": [source]}
    distances = airborne_geometry(state, "bag")
    assert distances is not None and distances[0] == 200 and distances[1] > 200.1
    player["foot"] = [200, 0, 0]
    assert airborne_geometry(state, "bag") is None
    player["foot"] = [200, 0, 12]
    source["obstructed"] = True
    assert airborne_geometry(state, "bag") is None


@pytest.mark.parametrize(
    "start, requested", [(0, 185), (275, 185), (185, 218), (217, 195)]
)
def test_range_bands_use_normal_movement_on_a_remote_client(
    start: int, requested: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Walk across the two-metre boundary without any host-authority input.

    Args:
        start: Initial horizontal separation in centimetres.
        requested: Centre of the requested physical measurement band.
        monkeypatch: Advance the isolated movement control without a wall-clock delay.
    """
    from unittest.mock import Mock

    from verifier.application import range_probe

    x = float(start)

    def drive(slot: int, op: str, **args: object) -> dict:
        """Return an observed footprint or deliver an ordinary movement key.

        Args:
            slot: Independent test player.
            op: Sample or normal held movement input.
            args: Key and duration for walking.

        Returns:
            Measured world state after the preceding move, or its input receipt.
        """
        nonlocal x
        assert slot == 0
        if op == "sample":
            return {
                "engine": {
                    "camera_yaw": 0,
                    "pawns": [{"own": True, "foot": [x, 0, 0]}],
                    "nearby": [
                        {"object": "bag", "ground": [0, 0, 0], "obstructed": False}
                    ],
                }
            }
        assert op == "hold" and args["key"] in ("w", "s")
        x += (1 if args["key"] == "w" else -1) * float(args["ms"]) * 0.22
        return {"delivered": True}

    monkeypatch.setattr(range_probe.time, "sleep", lambda _seconds: None)
    room = Mock()
    room.send.side_effect = drive
    result = range_probe.place(room, "bag", requested)
    assert abs(result["foot_cm"] - requested) <= 3.5
    with pytest.raises(ValueError):
        range_probe.place(room, "bag", 200)
