"""Check one registered PM7 workflow against the evidence from the shared run."""

from pathlib import Path
from typing import Literal, NamedTuple, TypedDict

from corpus import Area

__test__ = False


class CaseRecord(TypedDict):
    """One isolated job, or a job skipped because the suite exhausted its budget."""

    split: Literal["hidden", "visible"]
    name: str
    exit_status: int | Literal["TIMEOUT", "SKIPPED"]
    elapsed_ns: int
    passed: bool
    failed_fields: list[str]


class AreaMeasurements(TypedDict):
    """Per-case observations and the runner's independent aggregate counts."""

    cases: list[CaseRecord]
    hidden_pass: int
    hidden_total: int
    visible_pass: int
    visible_total: int
    complete: bool
    score: float


class VerificationContext(NamedTuple):
    """Trusted runtime paths and, during a check, the registered area and its results."""

    solver: Path
    private: Path
    manifest: Path
    output: Path
    budget_seconds: int
    area: Area | None = None
    evidence: AreaMeasurements | None = None


class CheckResult(NamedTuple):
    """One workflow's outcome with measured counts and timings."""

    requirement_id: str
    status: Literal["passed", "failed", "skipped"]
    explanation: str
    measurements: dict[str, float]


class VerificationResult(NamedTuple):
    """Whole-suite outcome, workflow evidence and Harbor's flat metrics."""

    passed: bool
    checks: tuple[CheckResult, ...]
    metrics: dict[str, int | float]


def test_accuracy(context: VerificationContext) -> CheckResult:
    """Check exactly one workflow using its job records and frozen denominators.

    Args:
        context: A registered area and measurements from the one suite run.

    Returns:
        The area passes when every example and hidden job passed. If the
        budget ran out before the first job, the area is skipped and earns zero.

    Raises:
        ValueError: Missing, duplicated or inconsistent records would produce
            an unreliable score. These are harness failures.
    """
    area, evidence = context.area, context.evidence
    if area is None or evidence is None:
        raise ValueError("An area and its measurements are required")
    requirement_id = f"step{area.id}"
    cases = evidence["cases"]
    hidden = [row for row in cases if row["split"] == "hidden"]
    visible = [row for row in cases if row["split"] == "visible"]
    seen = {(row["split"], row["name"]) for row in cases}
    if (
        len(cases) != len(seen)
        or len(cases) != area.hidden + area.visible
        or len(hidden) != area.hidden
        or len(visible) != area.visible
        or evidence["hidden_total"] != area.hidden
        or evidence["visible_total"] != area.visible
    ):
        raise ValueError(f"{requirement_id}: job inventory differs from manifest")
    hidden_pass = sum(row["passed"] for row in hidden)
    visible_pass = sum(row["passed"] for row in visible)
    complete = hidden_pass == area.hidden and visible_pass == area.visible
    if (
        hidden_pass != evidence["hidden_pass"]
        or visible_pass != evidence["visible_pass"]
        or evidence["score"] != hidden_pass / area.hidden
        or evidence["complete"] != complete
        or any(
            row["passed"] != (row["exit_status"] == 0 and not row["failed_fields"])
            for row in cases
        )
    ):
        raise ValueError(f"{requirement_id}: inconsistent case outcomes")
    skipped = sum(row["exit_status"] == "SKIPPED" for row in cases)
    summary = f"{hidden_pass}/{area.hidden} hidden jobs and {visible_pass}/{area.visible} examples passed"
    if skipped:
        summary += f", {skipped} not run because the suite time budget was exhausted"
    return CheckResult(
        requirement_id,
        "passed" if complete else "skipped" if skipped == len(cases) else "failed",
        summary,
        {
            "hidden_fraction": hidden_pass / area.hidden,
            "hidden_pass": hidden_pass,
            "hidden_total": area.hidden,
            "visible_pass": visible_pass,
            "visible_total": area.visible,
            "skipped": skipped,
            "elapsed_ns": sum(row["elapsed_ns"] for row in cases),
        },
    )
