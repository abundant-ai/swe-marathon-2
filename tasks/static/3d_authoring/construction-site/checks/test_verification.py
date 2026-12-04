"""Exercise the released grading entry point with reproducible images and judgments."""

from __future__ import annotations

import json
import sys
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from crossing_score import SITE_SHARE
from crossing_score import VISUAL as BRIDGE_VISUAL
from verify import (
    MANDATORY,
    NATIVE_SOURCES,
    PREREQUISITES,
    REQUIREMENTS,
    VerificationContext,
    VerificationResult,
    verify,
)
from visual_judge import RUBRIC, VIEW_SIZES, VIEWS, paired_images


@pytest.fixture
def context(tmp_path: Path) -> VerificationContext:
    """Return isolated candidate, render, reference and reporting paths for one test."""
    return VerificationContext(
        tmp_path / "submission.blend",
        tmp_path / "renders",
        tmp_path / "references",
        tmp_path / "report",
    )


def seed_scene(context: VerificationContext) -> dict[str, Any]:
    """Create synthetic complete trusted captures and a full-credit strict judge response.

    Args:
        context: Fresh test paths with no prior submission or outputs.
    Returns:
        Four-stage model evidence, which tests may change before injection.
    """
    context.submission.write_bytes(b"BLENDER fixture")
    context.renders.mkdir()
    context.references.mkdir()
    measurements = {
        "bounds_metres": [[-24, -18, -1], [24, 18, 10]],
        "ground": {"width": 48, "depth": 36, "center": [0, 0], "grade": 0},
        "external_files": 0,
        "saved_frame": 1,
        "editable_machines": dict.fromkeys(
            ("digger", "tipper", "crane", "mixer"), True
        ),
        "pose_geometry": {
            key: {
                "upper_changed_rays": 18,
                "base_changed_fraction": 0.0,
                "motion_supported": True,
            }
            for key in ("digger", "tipper", "mobile_crane", "mixer")
        },
    }
    (context.renders / "scene.json").write_text(json.dumps(measurements))
    native = json.loads(Path(__file__).with_name("calibration-v5.json").read_text())[
        "oracle_native"
    ]
    (context.renders / "crossing.json").write_text(json.dumps(native))
    for index, view in enumerate(VIEWS):
        image = Image.new("RGB", VIEW_SIZES[view], (index * 8, index * 8, index * 8))
        for directory in (context.renders, context.references):
            image.save(directory / (view + ".jpg"))
    grade = {"quarters": 4, "reason": "The fixture shows the feature.", "view": "front"}
    checklist = {key: dict(grade) for key in RUBRIC["checklist"]}
    checklist["workers"]["people"] = [
        {"view": "front", "landmark_and_pose": f"Fixture at station {i}."}
        for i in range(6)
    ]
    return {
        "bridge": {
            k: {"quarters": 4, "view": "side", "reason": "Fixture bridge visible."}
            for k in BRIDGE_VISUAL
        },
        "blind": dict.fromkeys(VIEWS, "A modeled site."),
        "checklist": checklist,
        "dimensions": {key: dict(grade) for key in RUBRIC["dimensions"]},
        "deductions": {
            key: {"present": False, "reason": "The view is clear.", "view": "front"}
            for key in RUBRIC["deductions"]
        },
    }


def replay(result: VerificationResult) -> float:
    """Independently reconstruct the unrounded reward from per-requirement observations.

    Args:
        result: Grader output without its original raw judge or scene records.
    Returns:
        Recalculated scalar, including the zero gate, partial grades and penalty cap.
    """
    checks = {r.requirement_id: r for r in result.checks}
    if checks["artifact.modeled_scene"].status != "passed":
        return 0.0
    site_gated = (
        checks["gate.recognizable"].status == "failed"
        or checks["defect.flat_scene"].status == "failed"
    )
    units = [
        r.measurements
        for k, r in checks.items()
        if k.startswith(("native.", "visual."))
    ]
    dims = [
        r.measurements["level"] for k, r in checks.items() if k.startswith("dimension.")
    ]
    deductions = sum(
        r.measurements["penalty"]
        for k, r in checks.items()
        if k.startswith("defect.") and r.measurements["present"]
    )
    weighted = sum(m["level"] * m["weight"] for m in units) / sum(
        m["weight"] for m in units
    )
    levels = {key: row.measurements["level"] for key, row in checks.items()}
    fulfilled = [
        min(levels["visual." + machine], levels["visual." + machine + "_pose"])
        for machine in ("digger", "tipper", "crane", "mixer")
    ]
    fulfilled.extend(levels["visual." + k] for k in ("workers", "structure", "terrain"))
    metrics = result.metrics
    site = max(
        0.0,
        metrics["checklist_share"] * weighted
        + metrics["dimensions_share"] * sum(fulfilled) / 7 * sum(dims) / len(dims)
        - min(metrics["max_deduction"], deductions),
    )
    return (0.0 if site_gated else SITE_SHARE * site) + sum(
        r.measurements["level"] * r.measurements["weight"]
        for k, r in checks.items()
        if k.startswith("bridge.")
    )


def test_registry() -> None:
    """Every native rule and every rubric leaf is registered with known prerequisites."""
    assert NATIVE_SOURCES.keys() == RUBRIC["native_weights"].keys()
    for prefix, group in (
        ("native", "native_weights"),
        ("visual", "checklist"),
        ("dimension", "dimensions"),
        ("defect", "deductions"),
    ):
        assert {
            key.removeprefix(prefix + ".")
            for key in PREREQUISITES
            if key.startswith(prefix + ".")
        } == RUBRIC[group].keys()
    assert all(
        prereq in PREREQUISITES
        for dependencies in PREREQUISITES.values()
        for prereq in dependencies
    )
    assert set(MANDATORY) <= PREREQUISITES.keys()


def test_each_registered_callable(context: VerificationContext) -> None:
    """Call every production check directly; the same scene gets one judge assessment."""
    verdict = seed_scene(context)
    with patch("test_accuracy.judge", new=AsyncMock(return_value=verdict)) as model:
        for requirement_id, (_, check) in REQUIREMENTS.items():
            result = check(context)
            assert result.requirement_id == requirement_id
            assert result.status == "passed"
        model.assert_awaited_once()


@pytest.mark.parametrize("kind", ["missing", "empty_file", "unreadable", "empty_scene"])
def test_invalid(context: VerificationContext, kind: str) -> None:
    """Candidate failures record a zero and identify every unavailable downstream check."""
    if kind != "missing":
        context.submission.write_bytes(
            b"" if kind == "empty_file" else b"BLENDER fixture"
        )
    if kind in ("unreadable", "empty_scene"):
        context.renders.mkdir()
        scene = (
            {"invalid": "Blender could not open the submitted project"}
            if kind == "unreadable"
            else {"bounds_metres": None, "saved_frame": 1, "external_files": 2}
        )
        (context.renders / "scene.json").write_text(json.dumps(scene))
    with patch("test_accuracy.judge", new_callable=AsyncMock) as model:
        result = verify(context)
        model.assert_not_awaited()
    checks = {r.requirement_id: r for r in result.checks}
    assert checks.keys() == PREREQUISITES.keys()
    assert not result.passed and result.metrics["reward"] == replay(result) == 0
    assert checks["visual.mixer"].status == "skipped"
    assert checks["visual.mixer"].measurements["unmet_prerequisites"] == [
        "artifact.modeled_scene"
    ]
    if kind == "empty_scene":
        assert checks["native.packed"].status == "failed"
        assert checks["native.opening_frame"].status == "passed"
    elif kind == "unreadable":
        assert checks["artifact.opens"].status == "failed"
    else:
        assert checks["artifact.present"].status == "failed"


@pytest.mark.parametrize(
    "case",
    [
        "complete",
        "partial_pose",
        "flat_gate",
        "recognition_gate",
        "deduction_cap",
        "one_worker",
        "frozen_fleet",
        "missing_mixer",
        "weak_depth",
        "detached_load",
    ],
)
def test_replay(context: VerificationContext, case: str) -> None:
    """Reproduce the score from requirement rows for successful, partial and gated scenes."""
    verdict = seed_scene(context)
    if case == "partial_pose":
        # Force a duplicate pose despite a full model grade and a second, partially realized motion.
        (context.renders / "tipper_81.jpg").write_bytes(
            (context.renders / "tipper.jpg").read_bytes()
        )
        verdict["checklist"]["mixer_pose"]["quarters"] = 2
    elif case == "flat_gate":
        verdict["deductions"]["flat_scene"]["present"] = True
    elif case == "one_worker":
        verdict["checklist"]["workers"]["people"] = verdict["checklist"]["workers"][
            "people"
        ][:1]
    elif case == "missing_mixer":
        verdict["checklist"]["mixer"]["quarters"] = 0
    elif case == "detached_load":
        verdict["checklist"]["crane_pose"]["quarters"] = 0
    elif case == "frozen_fleet":
        for machine in ("digger", "tipper", "mobile_crane", "mixer"):
            (context.renders / (machine + "_81.jpg")).write_bytes(
                (context.renders / (machine + ".jpg")).read_bytes()
            )
    elif case == "weak_depth":
        path = context.renders / "scene.json"
        readings = json.loads(path.read_text())
        readings["pose_geometry"]["tipper"]["motion_supported"] = False
        path.write_text(json.dumps(readings))
    elif case == "recognition_gate":
        for choice in verdict["checklist"].values():
            choice["quarters"] = 1
    elif case == "deduction_cap":
        for key in ("box_fleet", "unreadable", "unassembled"):
            verdict["deductions"][key]["present"] = True
    with patch("test_accuracy.judge", new=AsyncMock(return_value=verdict)) as model:
        result = verify(context)
        model.assert_awaited_once()
    rows = {r.requirement_id: r for r in result.checks}
    assert rows.keys() == PREREQUISITES.keys()
    stored = json.loads((context.out / "score-details.json").read_text())
    assert [r["requirement_id"] for r in stored["checks"]] == list(rows)
    assert (
        json.loads((context.out / "reward.json").read_text())["reward"]
        == result.metrics["reward"]
    )
    assert result.metrics["reward"] == pytest.approx(replay(result))
    if case == "complete":
        assert result.passed and result.metrics["reward"] == 1
    elif case == "partial_pose":
        assert not result.passed
        assert rows["visual.tipper_pose"].measurements["quarters"] == 4
        assert rows["visual.tipper_pose"].measurements["level"] == 0
        assert rows["visual.mixer_pose"].measurements["level"] == 0.5
        assert 0 < result.metrics["reward"] < 1
    elif case == "deduction_cap":
        assert result.metrics["deduction"] == 0.30
    elif case == "one_worker":
        assert rows["visual.workers"].measurements["level"] == pytest.approx(1 / 6)
        assert 0.80 < result.metrics["site_reward"] < 0.85
    elif case == "missing_mixer":
        assert rows["visual.mixer_pose"].measurements["level"] == 0
        assert 0.75 < result.metrics["site_reward"] < 0.88
    elif case == "frozen_fleet":
        assert 0.5 < result.metrics["site_reward"] < 0.65
    elif case == "weak_depth":
        assert rows["visual.tipper_pose"].measurements["level"] == 0.5
        assert rows["native.pose_geometry"].measurements["level"] == 0.75
    elif case == "detached_load":
        assert rows["visual.crane_pose"].measurements["motion_supported"] is True
        assert rows["visual.crane_pose"].measurements["level"] == 0
        assert rows["native.pose_geometry"].measurements["level"] == 0.75
        assert result.metrics["completion"] == pytest.approx(6 / 7)
    else:
        assert not result.passed and result.metrics["site_reward"] == 0
        assert result.metrics["reward"] == pytest.approx(1 - SITE_SHARE)


def test_infrastructure_failure(context: VerificationContext) -> None:
    """A lost trusted camera image aborts without publishing a stale or fabricated reward."""
    seed_scene(context)
    context.out.mkdir()
    (context.out / "reward.json").write_text('{"reward": 1}')
    (context.renders / "front.jpg").unlink()
    with pytest.raises(FileNotFoundError):
        verify(context)
    assert not (context.out / "reward.json").exists()


def test_crew_pair_preserves_both_full_views(tmp_path: Path) -> None:
    """Check the bottom and right edges of both images actually sent to the VLM.

    Args:
        tmp_path: Scratch location for the synthetic reference and artist JPEGs.
    """
    reference, submission = tmp_path / "reference", tmp_path / "submission"
    reference.mkdir()
    submission.mkdir()
    for name, size in VIEW_SIZES.items():
        for directory, color in (
            (reference, (250, 10, 10)),
            (submission, (10, 240, 10)),
        ):
            with Image.new("RGB", size, color) as photo:
                photo.save(directory / (name + ".jpg"))
    paired = paired_images(reference, submission)
    for index, name in enumerate(VIEWS):
        if name.startswith("crew_"):
            width, height = VIEW_SIZES[name]
            with Image.open(BytesIO(paired[2 * index + 1].data)) as sheet:
                assert sheet.size == (2 * width, height + 24)
                assert sheet.getpixel((width - 2, height + 22))[0] > 220
                assert sheet.getpixel((2 * width - 2, height + 22))[1] > 220
