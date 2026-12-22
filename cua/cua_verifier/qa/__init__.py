"""Task-level CUA verifier QA: parallel review, coverage discovery and calibration."""

from __future__ import annotations

from cua_verifier.qa.agents import (
    discover_coverage,
    load_coverage_result,
    load_session_result,
    session_complete,
    visit_session,
)
from cua_verifier.qa.challenge import (
    compare_baseline,
    exercise,
    metrics,
    observed_grade,
    read_controls,
    source_counts,
    summarize_calibration,
)
from cua_verifier.qa.models import (
    Challenges,
    Control,
    CoverageOutput,
    CoverageResult,
    Effect,
    Finding,
    Label,
    Observation,
    SessionOutput,
    SessionResult,
    SourceMeasure,
    Variant,
    WorkflowItem,
)
from cua_verifier.qa.report import render
from cua_verifier.qa.review import run_qa

__all__ = [
    "Challenges",
    "Control",
    "CoverageOutput",
    "CoverageResult",
    "Effect",
    "Finding",
    "Label",
    "Observation",
    "SessionOutput",
    "SessionResult",
    "SourceMeasure",
    "Variant",
    "WorkflowItem",
    "compare_baseline",
    "discover_coverage",
    "exercise",
    "load_coverage_result",
    "load_session_result",
    "metrics",
    "observed_grade",
    "read_controls",
    "render",
    "run_qa",
    "session_complete",
    "source_counts",
    "summarize_calibration",
    "visit_session",
]
