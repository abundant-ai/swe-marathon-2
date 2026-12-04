"""Run the site grader and retain a requirement-level record beside its reward."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from crossing_score import NATIVE as BRIDGE_NATIVE
from crossing_score import SITE_SHARE
from crossing_score import VISUAL as BRIDGE_VISUAL
from test_accuracy import CHECKLIST_SHARE, DIMENSIONS_SHARE, MAX_DEDUCTION, assess_scene
from visual_judge import RUBRIC

Status = Literal["passed", "failed", "skipped"]


@dataclass(frozen=True)
class VerificationContext:
    """Paths for the submitted file, trusted observations, reference views and output."""

    submission: Path
    renders: Path
    references: Path
    out: Path

    @cached_property
    def scene(self) -> dict[str, Any]:
        """Load the trusted Blender summary on the first check that needs it."""
        return json.loads((self.renders / "scene.json").read_text())

    @cached_property
    def assessment(self) -> dict[str, Any]:
        """Run the four judge stages and numeric scorer once per verification attempt.

        Returns:
            The shared measurements, judgments and unrounded scores for a modeled scene.
        Raises:
            Exception: Missing observations or model errors abort grading.
        """
        return assess_scene(self.scene, self.renders, self.references, self.out)


@dataclass(frozen=True)
class CheckResult:
    """One requirement, its outcome, the observation and any graded measurements."""

    requirement_id: str
    status: Status
    explanation: str
    measurements: Mapping[str, Any]


@dataclass(frozen=True)
class VerificationResult:
    """Completion of mandatory requirements, all outcomes and unrounded reward terms."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: Mapping[str, float]


# Each native item maps to the trusted measurement observed in Blender's scene.json.
NATIVE_SOURCES = {
    "width": ("ground", "width"),
    "depth": ("ground", "depth"),
    "centering": ("ground", "center"),
    "grade": ("ground", "grade"),
    "packed": ("external_files",),
    "editable": ("editable_machines",),
    "pose_geometry": ("pose_geometry",),
    "opening_frame": ("saved_frame",),
}
PRESENT = "artifact.present"
OPEN = "artifact.opens"
MODELED = "artifact.modeled_scene"


def observed(
    requirement_id: str, level: float, explanation: str, **measurements: Any
) -> CheckResult:
    """Record a full or unmet requirement while retaining its partial credit.

    Args:
        requirement_id: Stable name from PREREQUISITES.
        level: Effective grade from zero through one. One means fully satisfied.
        explanation: Human-readable observation or stated threshold.
        measurements: Underlying readings, judge response or term in the reward.
    Returns:
        A result whose status distinguishes full satisfaction from partial completion.
    """
    return CheckResult(
        requirement_id,
        "passed" if level == 1 else "failed",
        explanation,
        {"level": float(level), **measurements},
    )


def test_artifact_present(context: VerificationContext) -> CheckResult:
    """Check that the delivered path is a regular nonempty file.

    Args:
        context: Evaluation paths containing the declared submission.
    Returns:
        File-presence outcome, before Blender observations are needed.
    """
    artifact = context.submission
    present = (
        not artifact.is_symlink() and artifact.is_file() and artifact.stat().st_size > 0
    )
    return observed(
        PRESENT, float(present), "A regular nonempty Blender file is required."
    )


def test_artifact_opens(context: VerificationContext) -> CheckResult:
    """Read the isolated Blender runner's success or diagnostic for this file.

    Args:
        context: Evaluation with an existing submission and staged native summary.
    Returns:
        A failed opening check for a malformed project, or confirmation it opened.
    """
    error = context.scene.get("invalid")
    return observed(OPEN, float(not error), error or "Blender opened the file.")


def test_artifact_modeled(context: VerificationContext) -> CheckResult:
    """Check whether Blender found renderable geometry after opening the artifact.

    Args:
        context: Evaluation with a successfully opened Blender scene.
    Returns:
        The observed metre bounds and the geometry-presence outcome.
    """
    bounds = context.scene["bounds_metres"]
    return observed(
        MODELED,
        float(bounds is not None),
        "Blender measured the bounds of renderable geometry.",
        bounds_metres=bounds,
    )


def native_requirement(context: VerificationContext, key: str) -> CheckResult:
    """Report one measured requirement and the level assigned by the numeric scorer.

    Args:
        context: Shared Blender measurements and, for modeled scenes, image judgments.
        key: A native rubric key. Only packing and opening frame apply to empty scenes.
    Returns:
        The original measurement, effective grade and checklist weight for this item.
    """
    source: Any = context.scene
    for field in NATIVE_SOURCES[key]:
        source = source[field]
    evidence = {"observed": source, "weight": RUBRIC["native_weights"][key]}
    if context.scene["bounds_metres"] is None:
        expected = {"packed": 0, "opening_frame": 1}[key]
        evidence["expected"] = expected
        level = float(source == expected)
    else:
        level = context.assessment["effective_native_levels"][key]
        if key == "editable":
            evidence["appearance"] = {
                k: context.assessment["effective_visual_levels"][k] for k in source
            }
    return observed(
        f"native.{key}",
        level,
        f"Blender measured {'.'.join(NATIVE_SOURCES[key])}.",
        **evidence,
    )


def visual_requirement(context: VerificationContext, key: str) -> CheckResult:
    """Report one visual criterion with its judge evidence and any duplicate-pose override.

    Args:
        context: Evaluation containing shared images, grade and model response.
        key: The visual checklist key to read.
    Returns:
        The effective level, captured view, raw model grade and any override.
    """
    assessment = context.assessment
    choice = assessment["judge"]["checklist"][key]
    duplicate = key in assessment["identical_pose_overrides"]
    explanation = choice["reason"]
    evidence = {}
    if key == "workers":
        evidence["people"] = choice["people"]
        explanation += (
            f" {len(choice['people'])} of six distinct people were identified."
        )
    if key.endswith("_pose"):
        machine = key.removesuffix("_pose")
        evidence["motion_supported"] = assessment["native"]["pose_geometry"][machine]
        evidence["machine_level"] = assessment["effective_visual_levels"][machine]
        if not evidence["motion_supported"]:
            explanation += (
                " Blender could not corroborate the moving part on a stationary base."
            )
    if duplicate:
        explanation = "The two pose images are pixel-identical."
    return observed(
        f"visual.{key}",
        assessment["effective_visual_levels"][key],
        explanation,
        weight=RUBRIC["checklist"][key][0],
        quarters=choice["quarters"],
        view=choice["view"],
        identical_pose_override=duplicate,
        **evidence,
    )


def dimension_requirement(context: VerificationContext, key: str) -> CheckResult:
    """Read one whole-scene quality judgment from the shared assessment.

    Args:
        context: Evaluation with completed judge responses.
        key: The quality dimension to read.
    Returns:
        The observed view and explanation with a normalized quarter-step level.
    """
    choice = context.assessment["judge"]["dimensions"][key]
    return observed(
        f"dimension.{key}",
        choice["quarters"] / 4,
        choice["reason"],
        quarters=choice["quarters"],
        view=choice["view"],
    )


def defect_requirement(context: VerificationContext, key: str) -> CheckResult:
    """Read one defect decision and its penalty from the shared assessment.

    Args:
        context: Evaluation with completed judge responses.
        key: Defect identifier from the declared deduction rubric.
    Returns:
        The finding, supporting view and available penalty when the defect is present.
    """
    choice = context.assessment["judge"]["deductions"][key]
    return observed(
        f"defect.{key}",
        float(not choice["present"]),
        choice["reason"],
        present=choice["present"],
        view=choice["view"],
        penalty=RUBRIC["deductions"][key][0],
    )


def test_recognizable(context: VerificationContext) -> CheckResult:
    """Check whether any visual criterion reaches the existing recognition threshold.

    Args:
        context: Evaluation with effective visual levels, including pose overrides.
    Returns:
        The maximum level and whether a recognizable feature is present.
    """
    maximum = max(context.assessment["effective_visual_levels"].values())
    return observed(
        "gate.recognizable",
        float(maximum >= 0.5),
        "At least one required visual feature must reach half credit.",
        maximum_level=maximum,
    )


Check = Callable[[VerificationContext], CheckResult]


def crossing_requirement(context: VerificationContext, key: str) -> CheckResult:
    """Report one native installation or photographic fabrication requirement.

    Args:
        context: Single assessment with trusted native observations and all judge decisions.
        key: Independently weighted bridge criterion.
    Returns:
        Effective grade and its reward weight. Model decisions additionally carry
        the observed view and explanation; native evidence lives in crossing.json.
    """
    result = context.assessment
    if key in BRIDGE_NATIVE:
        return observed(
            "bridge." + key,
            result["bridge_native"][key],
            "Measured on the reopened bridge through the lift and width edit.",
            weight=BRIDGE_NATIVE[key],
            source="renders/crossing.json",
        )
    verdict = result["judge"]["bridge"][key]
    return observed(
        "bridge." + key,
        result["bridge_visual"][key],
        verdict["reason"],
        weight=BRIDGE_VISUAL[key],
        view=verdict["view"],
        quarters=verdict["quarters"],
    )


def bind_requirement(
    probe: Callable[[VerificationContext, str], CheckResult], key: str
) -> Check:
    """Bind one rubric key to a single-context requirement entry point.

    Args:
        probe: Check implementation for one family of rubric criteria.
        key: Specific declared criterion this entry must grade.
    Returns:
        A typed requirement callable that reads the shared assessment on demand.
    """

    def test_requirement(context: VerificationContext) -> CheckResult:
        """Return this registered requirement's outcome from shared evaluation evidence."""
        return probe(context, key)

    return test_requirement


REQUIREMENTS: dict[str, tuple[tuple[str, ...], Check]] = {
    PRESENT: ((), test_artifact_present),
    OPEN: ((PRESENT,), test_artifact_opens),
    MODELED: ((OPEN,), test_artifact_modeled),
    **{
        f"native.{k}": (
            (OPEN,) if k in ("packed", "opening_frame") else (MODELED,),
            bind_requirement(native_requirement, k),
        )
        for k in RUBRIC["native_weights"]
    },
    **{
        f"visual.{k}": ((MODELED,), bind_requirement(visual_requirement, k))
        for k in RUBRIC["checklist"]
    },
    **{
        f"dimension.{k}": ((MODELED,), bind_requirement(dimension_requirement, k))
        for k in RUBRIC["dimensions"]
    },
    **{
        f"defect.{k}": ((MODELED,), bind_requirement(defect_requirement, k))
        for k in RUBRIC["deductions"]
    },
    "gate.recognizable": ((MODELED,), test_recognizable),
    **{
        f"bridge.{k}": ((MODELED,), bind_requirement(crossing_requirement, k))
        for k in (*BRIDGE_NATIVE, *BRIDGE_VISUAL)
    },
}
PREREQUISITES = {key: dependencies for key, (dependencies, _) in REQUIREMENTS.items()}
# The 3D-asset condition is checked by defect.flat_scene. Other deductions and the
# eight whole-scene quality dimensions affect the continuous reward.
MANDATORY = tuple(
    key
    for key in REQUIREMENTS
    if not key.startswith(("dimension.", "defect.")) or key == "defect.flat_scene"
)


def verify(context: VerificationContext) -> VerificationResult:
    """Evaluate a submission, save its requirement evidence, then publish the reward.

    Args:
        context: Trusted submission, rendered evidence, references and output paths.
    Returns:
        A result with all registered checks. Missing or unreadable artifacts fail
        the applicable prerequisite. Checks that need unavailable evidence are skipped.
    Raises:
        Exception: Incomplete trusted observations, judge outages and write errors
            abort grading before publication. A previous reward is removed at entry.
    """
    context.out.mkdir(parents=True, exist_ok=True)
    reward_file = context.out / "reward.json"
    for name in ("reward.json", "reward.txt", "score-details.json"):
        (context.out / name).unlink(missing_ok=True)
    # Each attempt gets fresh caches, including retries with the same input context.
    attempt = replace(context)
    records: dict[str, CheckResult] = {}
    for requirement_id, (prerequisites, test_requirement) in REQUIREMENTS.items():
        unmet = [key for key in prerequisites if records[key].status != "passed"]
        if unmet:
            check = CheckResult(
                requirement_id,
                "skipped",
                "Required evidence is unavailable.",
                {"unmet_prerequisites": unmet},
            )
        else:
            check = test_requirement(attempt)
            if check.requirement_id != requirement_id:
                raise ValueError(f"wrong requirement returned for {requirement_id}")
        records[requirement_id] = check
    if records[MODELED].status == "passed":
        report = dict(attempt.assessment)
    elif records[PRESENT].status == "passed":
        report = {"status": "invalid_submission", "reward": 0.0, "scene": attempt.scene}
    else:
        report = {"status": "missing_or_empty_submission", "reward": 0.0}
    metrics: dict[str, float] = {"reward": report["reward"]}
    if report["status"] == "ok":
        metrics.update(
            checklist=report["checklist"],
            site_reward=report["site_reward"],
            site_share=SITE_SHARE,
            installation_term=report["reward_terms"]["installation"],
            fabrication_term=report["reward_terms"]["fabrication"],
            dimensions=report["dimensions"],
            completion=report["completion"],
            distinct_workers_seen=report["distinct_workers_seen"],
            deduction=report["deduction"],
            checklist_share=CHECKLIST_SHARE,
            dimensions_share=DIMENSIONS_SHARE,
            max_deduction=MAX_DEDUCTION,
            gate_triggered=float(bool(report["gates"])),
        )
    result = VerificationResult(
        all(records[k].status == "passed" for k in MANDATORY),
        tuple(records[k] for k in PREREQUISITES),
        metrics,
    )
    report.update(asdict(result))
    (context.out / "score-details.json").write_text(json.dumps(report, indent=2))
    pending = context.out / "reward.tmp"
    pending.write_text(json.dumps({"reward": metrics["reward"]}) + "\n")
    pending.replace(reward_file)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("submission", "renders", "references", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    result = verify(VerificationContext(**vars(parser.parse_args())))
    print(json.dumps({"reward": result.metrics["reward"]}))
