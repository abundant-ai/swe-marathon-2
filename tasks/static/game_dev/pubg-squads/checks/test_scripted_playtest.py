"""Regression checks for named native captures and their independent visual review."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from room_worker import input_arguments
from verifier.application.media import Display
from verifier.judging import scripted_frames
from verifier.judging.manual_map import diagram_labels
from verifier.judging.visual import VisualDecision
from verifier.ue_playtest import capture_scene, load_scenes


def test_every_prescribed_input_uses_the_native_worker() -> None:
    """Check every shipped route against the real keyboard and pointer mapping."""
    player = Mock(display=Display("test", 100, Path("/private/authority"), 1280, 720))
    for scene in load_scenes().values():
        for point in scene.checkpoints:
            if point.action:
                assert input_arguments(player, point.action.model_dump())


def test_body_judge_requires_both_sides_of_the_same_shot(tmp_path: Path) -> None:
    """Reject a body review if one profile disappears just as the crouched actor fires.

    Args:
        tmp_path: A verifier-owned capture index whose remaining records cover all cameras.
    """
    scene = load_scenes()["presentation.body"]
    assert scene.observers == (0, 1, 2)
    checkpoints = tuple(point.name for point in scene.checkpoints)
    shot = next(point for point in scene.checkpoints if point.name == "shot-while-low")
    assert shot.burst and shot.action.slot == 0 and shot.action.button == 1
    rows = [
        {"checkpoint": name, "slot": seat, "name": f"{name}-seat{seat}.png"}
        for name in checkpoints
        for seat in scene.observers
        if (name, seat) != (shot.name, 2)
    ]
    (tmp_path / "summary.json").write_text(json.dumps({"shots": rows, "inputs": []}))
    with pytest.raises(ValueError, match="missing"):
        scripted_frames.judge_script(
            Mock(), tmp_path, scene.objective, checkpoints, scene.observers
        )


def test_matched_trigger_and_optical_holds() -> None:
    """Send equal native mouse holds in both modes and sample each fitted sight from both cameras."""
    player = Mock(display=Display("test", 100, Path("/private/authority"), 1280, 720))
    scenes = load_scenes()
    triggers = [
        p.action
        for p in scenes["combat.use"].checkpoints
        if p.action and p.action.op == "click"
    ]
    assert len(triggers) == 2
    for action in triggers:
        assert input_arguments(player, action.model_dump())[-6:] == (
            "mousedown",
            "1",
            "sleep",
            "0.9",
            "mouseup",
            "1",
        )
    for criterion, count in (("items.catalog", 2), ("items.compatibility", 4)):
        actions = [p.action for p in scenes[criterion].checkpoints if p.held_view]
        assert len(actions) == count
        for action in actions:
            assert input_arguments(player, action.model_dump())[-6:] == (
                "mousedown",
                "3",
                "sleep",
                "1.8",
                "mouseup",
                "3",
            )


def test_named_capture_and_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Require both camera angles, exact input order and untouched frame bytes.

    Args:
        tmp_path: Fresh private evidence directory.
        monkeypatch: Replace the model and clock for this transport control.
    """
    scene = load_scenes()["presentation.maphud"]
    room = Mock(root=tmp_path)
    receipts = []
    counter = 0
    for point in scene.checkpoints:
        if point.action:
            receipts.append(
                {
                    "sequence": counter,
                    "slot": point.action.slot,
                    "input": ["key", "m"],
                    "delivered": True,
                }
            )
            counter += 1
        for slot in scene.observers:
            source = tmp_path / f"original-{counter}.png"
            source.write_bytes(source.name.encode())
            receipts.append(
                {
                    "relative_path": source.name,
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                    "slot": slot,
                    "sequence": counter,
                    "elapsed_ns": counter * 1000000,
                }
            )
            counter += 1
    room.send.side_effect = receipts
    monkeypatch.setattr("verifier.ue_playtest.time.sleep", Mock())
    run = tmp_path / "private"
    evidence = capture_scene(room, scene, run)
    assert len(evidence.views) == 14
    assert [e["slot"] for e in evidence.inputs] == [0, 4, 0, 4, 0, 4]
    decision = VisualDecision(
        outcome="demonstrated", frames=[0, 3], explanation="Test transport."
    )
    review = Mock(return_value=decision)
    monkeypatch.setattr(scripted_frames, "review_sequence", review)
    names = tuple(p.name for p in scene.checkpoints)
    assert (
        scripted_frames.judge_script(
            Mock(), run, scene.objective, names, scene.observers
        )
        == decision
    )
    assert len(review.call_args.args[2]) == len(evidence.views)
    index = json.loads((run / "summary.json").read_text())
    (run / "shots" / index["shots"][0]["name"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        scripted_frames.judge_script(
            Mock(), run, scene.objective, names, scene.observers
        )
    index["shots"].pop(0)
    (run / "summary.json").write_text(json.dumps(index))
    with pytest.raises(ValueError, match="missing"):
        scripted_frames.judge_script(
            Mock(), run, scene.objective, names, scene.observers
        )


def test_names_in_a_list_or_table_require_spatial_review() -> None:
    """A real road diagram has geometry; ordinary lists and tables still need review."""
    assert not diagram_labels(
        "| Landmark | Loot |\n| --- | --- |\n| Farm | car |\n| Depot | car |\n| Ridge | car |"
    )
    assert not diagram_labels("---\n    - Farm\n      - Depot\n        - Ridge")
    assert set(
        diagram_labels(
            "    Farm          Depot\n=====+==============+====\n          Ridge"
        )
    ) == {"farm", "depot", "ridge"}
