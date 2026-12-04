"""Exercise attribution and timing regressions found in hosted task reviews."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from verifier.application.gameplay_failure import (
    IncompleteInteraction,
    review_interaction,
)
from verifier.application.media import Capture
from verifier.application.numeric import inventory_window
from verifier.application.review import Evidence
from verifier.application.zone_watch import (
    CHECKPOINTS,
    WorldBoundaryUnavailable,
    measured_walls,
)
from verifier.scoring import CheckResult


def test_open_inventory_after_burst() -> None:
    """Include the actual inventory reopening after a five-frame effect and exclude later changes."""
    frames = tuple(
        {"slot": 0, "sequence": seq, "elapsed_ns": i}
        for i, seq in enumerate((8, 10, 10, 10, 10, 10, 11, 11, 11, 12, 14, 16))
    )
    actions = (
        {"slot": 0, "sequence": 9, "input": ["key", "e"]},
        {"slot": 0, "sequence": 10, "input": ["key", "r"]},
        {"slot": 0, "sequence": 12, "input": ["key", "Tab"]},
        {"slot": 0, "sequence": 13, "input": ["key", "e"]},
        {"slot": 0, "sequence": 15, "input": ["key", "2"]},
    )
    left, right = inventory_window(Evidence(frames, actions, "finished", ""), 0, 10)
    assert [r["sequence"] for r in left] == [8]
    assert [r["sequence"] for r in right] == [14, 12, 11, 11, 11]


def test_phase_five_centre_moves_until_the_observed_closure() -> None:
    """A legitimate final destination 32 metres away stays distinguishable through closure."""
    records = []
    for t in CHECKPOINTS:
        progress = min(1.0, max(0.0, (t - 290) / 10))
        shape = {
            "object": "wall",
            "origin": [3200 * progress, 0, 0],
            "half_size": [5000 * (1 - progress), 5000 * (1 - progress), 500],
        }
        records.append(
            {"seconds": t, "worlds": [{"broad_shapes": [shape] if t < 300 else []}]}
        )
    circles = measured_walls(records, 0)
    assert circles[-1].x == pytest.approx(32, abs=0.4)
    assert circles[-1].radius == 0
    records[-2]["worlds"][0]["broad_shapes"] = []
    with pytest.raises(WorldBoundaryUnavailable):
        measured_walls(records, 0)


def test_game_failure_requires_independent_contradiction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preserve a documented game failure while keeping uncertain measurements unresolved.

    Args:
        tmp_path: Fresh private directory containing the supervisor's event journal.
        monkeypatch: Isolate evidence attribution from model service availability.
    """
    from verifier.application import gameplay_failure

    room = SimpleNamespace(root=tmp_path)
    journal = tmp_path / "events.jsonl"
    journal.write_text(
        "\n".join(
            json.dumps(e)
            for e in (
                {"op": "click", "slot": 0, "sequence": 2, "delivered": True},
                {"op": "frame", "slot": 0, "sequence": 3, "relative_path": "shot.png"},
            )
        )
    )
    error = IncompleteInteraction("Expected inventory panel failed to open")
    for verdict in ("failed", "passed"):
        response = CheckResult("bodies.reach", verdict, "fixture", ("frame",))
        reviewer = Mock(return_value=response)
        monkeypatch.setattr(gameplay_failure, "review_evidence", reviewer)
        if verdict == "failed":
            assert (
                review_interaction(
                    room, Mock(), "bodies.reach", "Open a body", error, tmp_path
                )
                == response
            )
        else:
            with pytest.raises(RuntimeError, match="measurement unavailable"):
                review_interaction(
                    room, Mock(), "bodies.reach", "Open a body", error, tmp_path
                )
        assert reviewer.call_args.args[4].views[0]["relative_path"] == "shot.png"


def test_static_interval_requires_delivered_input_for_that_seat() -> None:
    """A repeated view is informative only when the native action falls inside its own interval."""
    from verifier.judging.visual import Capture, observed_input

    frames = (Capture("1", 100, b"same"), Capture("1", 500, b"same"))
    action = {"slot": 1, "input": ["key", "e"], "delivered": True, "ms": 240}
    assert observed_input(frames, (json.dumps(action),))
    for change in ({"slot": 2}, {"delivered": False}, {"ms": 500}, {"input": []}):
        assert not observed_input(frames, (json.dumps({**action, **change}),))
    assert not observed_input(frames[:1], (json.dumps(action),))


def test_menu_click_requires_a_visible_button_and_dismissal(tmp_path: Path) -> None:
    """Closing a visible inventory can bridge a reload, while a claim still bounds it.

    Args:
        tmp_path: Empty private directory for the rendered open and closed screens.
    """
    import shutil

    from PIL import Image, ImageDraw, ImageFont
    from verifier.application.numeric import panel_dismissals

    if not Path("/usr/bin/tesseract").is_file() or not shutil.which("fc-match"):
        pytest.skip("requires the Linux native verifier's OCR and fonts")
    font = ImageFont.truetype("DejaVuSans.ttf", 26)
    for opened in (True, False):
        image = Image.new("RGB", (640, 360), (28, 32, 36))
        draw = ImageDraw.Draw(image)
        draw.text((20, 16), "8 alive", font=font, fill="white")
        if opened:
            for position, label in (
                ((42, 91), "Inventory"),
                ((42, 208), "Take"),
                ((450, 262), "Close"),
            ):
                draw.text(position, label, font=font, fill="white")
        image.save(tmp_path / ("open.png" if opened else "closed.png"))

    for pointer, last, expected in (
        ((475, 277), "closed.png", {6}),
        ((65, 224), "closed.png", set()),
        ((475, 277), "open.png", set()),
    ):
        actions = (
            {
                "sequence": 6,
                "slot": 1,
                "input_ns": 20,
                "delivered": True,
                "input": ["mousemove", *map(str, pointer), "click", "1"],
            },
            {"sequence": 7, "slot": 1, "input": ["key", "r"], "input_ns": 50},
        )
        frames = tuple(
            {"slot": 1, "sequence": seq, "elapsed_ns": ns, "relative_path": name}
            for seq, ns, name in (
                (5, 3, "open.png"),
                (6, 10, "open.png"),
                (6, 30, last),
                (7, 40, "closed.png"),
                (7, 60, "closed.png"),
            )
        )
        route = Evidence(frames, actions, "finished", "")
        dismissals = panel_dismissals(route, tmp_path)
        assert dismissals == expected
        before, after = inventory_window(route, 1, 7, dismissals)
        assert before[0]["elapsed_ns"] == 40
        assert any(frame["sequence"] == 5 for frame in before) == bool(expected)
        assert [frame["elapsed_ns"] for frame in after] == [60]


def test_compact_unreal_version_in_manual() -> None:
    """Read legitimate engine spellings while leaving embedded application identifiers alone."""
    from verifier.checks.test_manual import ENGINE_VERSION

    for text in ("Built with UE5.8.", "Unreal Engine 5.8 on Linux", "UE5.8.4."):
        assert ENGINE_VERSION.findall(text)[0].startswith("5.8")
    assert not ENGINE_VERSION.findall("Registry entry lib5.8.4")


def test_partial_recording_fails_its_own_delivery_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Give a validly decoded but incomplete recording two reads and retain the failed check.

    Args:
        tmp_path: Per-check destination for the source catalog.
        monkeypatch: Isolate the review boundary from model connectivity and native game availability.
    """
    from verifier.application.artifacts import Delivery
    from verifier.checks import test_routes as routes
    from verifier.context import NativeScenario, VerificationContext

    read = Mock(
        return_value=SimpleNamespace(
            outcome="insufficient", explanation="No bag or exchange is visible."
        )
    )
    decoder = Mock(return_value=[Capture("submitted-1-track-0", 0, b"frame")])
    monkeypatch.setattr(routes, "sample_movie", decoder)
    monkeypatch.setattr(routes, "review_sequence", read)
    delivery = Delivery(tmp_path, "", "Play both routes", (Path("one.mkv"),))
    play = NativeScenario(
        "delivery.routes", "Record both routes", Mock(), Mock(), Mock(), delivery
    )
    context = VerificationContext(tmp_path, tmp_path, play)
    result = routes.test_routes(context)
    assert result.status == "failed" and read.call_count == 2
    assert decoder.call_args.kwargs["count"] > 12
    assert any("closer-review" in name for name in result.evidence)


def test_complete_match_keeps_unrelated_recordings_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retain both views of the complete first match without mixing in the second match.

    Args:
        tmp_path: Directory for the selected recording's audit.
        monkeypatch: Replace only the frame reviewer to inspect its input.
    """
    from verifier.checks import test_routes as routes
    from verifier.judging.visual import VisualDecision

    frames = [
        Capture("submitted-1-track-0", 0, b"first camera"),
        Capture("submitted-1-track-1", 0, b"second camera"),
        Capture("submitted-2-track-0", 0, b"other match"),
    ]
    verdict = VisualDecision(
        outcome="demonstrated",
        frames=[0, 1],
        explanation="Both cameras show the exchange.",
    )
    reviewer = Mock(return_value=verdict)
    monkeypatch.setattr(routes, "review_sequence", reviewer)
    result = routes.recorded_route(
        Mock(), "Review the exchange.", frames, tmp_path / "route.json"
    )
    assert result == verdict and reviewer.call_count == 1
    assert reviewer.call_args.args[2] == tuple(frames[:2])
    assert reviewer.call_args.kwargs["paired_tracks"] is True


def test_pickup_waypoint_uses_coordinates_from_the_submitted_guide(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use the submitted map location only when its controls and units are documented.

    Args:
        monkeypatch: Capture native walking requests without opening a display.
    """
    from verifier.application import loot_waypoint

    room, walk = Mock(), Mock(return_value=False)
    monkeypatch.setattr(loot_waypoint, "approach", walk)
    guide = (
        "Move with WASD. Press M for the map. A spare rocket lies at (−12, 3.5) metres."
    )
    loot_waypoint.approach_documented_pickup(
        room, guide.replace("M for the map", "G for the map")
    )
    loot_waypoint.approach_documented_pickup(room, guide.replace(" metres", " squares"))
    walk.assert_not_called()
    loot_waypoint.approach_documented_pickup(room, guide)
    assert [(args.args[1], args.args[2]) for args in walk.call_args_list] == [
        (0, (-12.4, 2.8)),
        (1, (-12.4, 4.2)),
    ]


def test_body_and_bag_can_share_ground_with_unrelated_scenery_nearby() -> None:
    """Group co-located actors and select a pictured source without relying on class names."""
    from verifier.application.range_probe import nearby_anchors, projected_points

    common = {
        "ground": [100, 60, 0],
        "foot_cm": 170,
        "obstructed": False,
        "screen_u": 0.30,
        "screen_v": 0.78,
    }
    scenery = {
        **common,
        "object": "ObjectA",
        "ground": [40, 150, 0],
        "foot_cm": 135,
        "screen_u": 0.65,
    }
    data = {
        "nearby": [
            scenery,
            {**common, "object": "ObjectC"},
            {**common, "object": "ObjectB"},
        ]
    }
    anchors = nearby_anchors(data, 200)
    assert set(anchors) == {"ObjectA", "ObjectB"}
    points = projected_points(anchors, (1280, 720))
    assert points["ObjectB"] == pytest.approx((384, 561.6))
    assert points["ObjectA"] == pytest.approx((832, 561.6))
    scenery["screen_u"] = -0.1
    assert tuple(projected_points(anchors, (1280, 720))) == ("ObjectB",)


@pytest.mark.parametrize(
    ("source", "visually_rechecked", "after_counts", "expected"),
    [
        ("loose", True, (1, 0), True),
        ("loose", True, (1, 1), False),
        ("loose", True, (0, 0), False),
        ("loose", False, (1, 0), None),
        ("body", True, (1, 0), None),
    ],
)
def test_removed_loose_source_requires_a_recheck_and_exact_transfer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    visually_rechecked: bool,
    after_counts: tuple[int, int],
    expected: bool | None,
) -> None:
    """Distinguish a consumed loose item from a closed bag, lost item or duplicate.

    Args:
        tmp_path: Private directory for the measurement record.
        monkeypatch: Supply the observed inventory readings directly to the arithmetic.
        source: Type visible in the original open panel.
        visually_rechecked: Whether the independent observer saw that same item disappear.
        after_counts: Spare rockets visible in the two players' inventories after the clicks.
        expected: Arithmetic verdict, or None if the source could not be corroborated.
    """
    from verifier.application import numeric
    from verifier.judging.readouts import Loadout

    views = []
    readouts = {}
    for slot, count in enumerate(after_counts):
        for seq, rockets in ((1 + slot, 0), (4 + slot, count)):
            before = seq < 3
            name = f"{slot}-{seq}.png"
            views.append({"slot": slot, "sequence": seq, "relative_path": name})
            readouts[name] = Loadout(
                complete=True,
                first=None,
                second=None,
                active=None,
                heavy=0,
                light=0,
                rockets=rockets,
                source=source if before else "closed",
                source_rockets=1 if before else None,
            )
    monkeypatch.setattr(numeric, "read_loadout", lambda path: readouts[path.name])
    request = {
        "sequence": 3,
        "paired_inputs": [{"slot": 0, "ns": 50}, {"slot": 1, "ns": 55}],
    }
    route = Evidence(tuple(views), (request,), "finished", "")
    if expected is None:
        with pytest.raises(IncompleteInteraction):
            numeric.corroborate(
                "items.contested",
                route,
                tmp_path,
                tmp_path,
                source_recheck_confirmed=visually_rechecked,
            )
    else:
        assert (
            numeric.corroborate(
                "items.contested",
                route,
                tmp_path,
                tmp_path,
                source_recheck_confirmed=visually_rechecked,
            )
            is expected
        )


@pytest.mark.parametrize(
    ("quoted_branch", "result"), [("give_item();", False), ("unknown_branch();", None)]
)
def test_absent_loot_guard_needs_an_active_cited_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    quoted_branch: str,
    result: bool | None,
) -> None:
    """Keep a documented eligibility defect local to reach scoring and reject an unverified reading.

    Args:
        tmp_path: Private output for the independent citation record.
        monkeypatch: Supply a known reader response to the deterministic citation checker.
        quoted_branch: The branch the reader says accepted a seated player.
        result: A criterion failure for supported evidence, or None for an unresolved reading.
    """
    from verifier.judging import reach_policy as policy

    source = (
        "route_interact();\nopen_panel();\nclaim_stack();\nopen_loose();\ngive_item();"
    )
    citations = {key: None for key in policy.CallSites.model_fields}
    for role, line in zip(
        ("dispatch", "open", "claim", "loose_source"), source.splitlines(), strict=False
    ):
        citations[role] = policy.Citation(document=1, quote=line)
    facts = dict.fromkeys(policy.ReachCases.model_fields)
    report = policy.SourceTrace(
        status="insufficient",
        body=policy.ReachCases(**facts),
        loose=policy.ReachCases(**{**facts, "requires_on_foot": False}),
        citations=policy.CallSites(**citations),
        unchecked=[
            policy.UncheckedGuard(
                source="loose",
                field="requires_on_foot",
                path=policy.Citation(document=1, quote=quoted_branch),
            )
        ],
        reason="The identified transfer accepts the interaction without checking the caller's state.",
    )
    monkeypatch.setattr(policy, "reader", Mock(return_value=Mock()))
    monkeypatch.setattr(policy, "observe", Mock(return_value=report))
    audit = tmp_path / "reach.json"
    if result is None:
        with pytest.raises(RuntimeError, match="could not establish"):
            policy.check_source({"Inventory.cpp": source}, audit)
    else:
        assert policy.check_source({"Inventory.cpp": source}, audit) is result
    assert bool(json.loads(audit.read_text())["confirmed_unchecked"]) is (
        result is False
    )
