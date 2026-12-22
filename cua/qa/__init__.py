"""Task-level CUA verifier QA: parallel review, coverage discovery and calibration."""

from __future__ import annotations

from cua.qa.challenge import (
    compare_baseline,
    exercise,
    metrics,
    observed_grade,
    read_controls,
    source_counts,
    summarize_calibration,
)
from cua.qa.models import (
    Challenges,
    Control,
    CoverageOutput,
    CoverageResult,
    Effect,
    Finding,
    HelperCheck,
    Label,
    Observation,
    SessionOutput,
    SessionResult,
    SourceMeasure,
    Variant,
    WorkflowItem,
)
from cua.qa.report import render
from cua.qa.review import run_qa

__all__ = [
    "Challenges",
    "Control",
    "CoverageOutput",
    "CoverageResult",
    "Effect",
    "Finding",
    "HelperCheck",
    "Label",
    "Observation",
    "SessionOutput",
    "SessionResult",
    "SourceMeasure",
    "Variant",
    "WorkflowItem",
    "compare_baseline",
    "exercise",
    "metrics",
    "observed_grade",
    "read_controls",
    "render",
    "run_qa",
    "source_counts",
    "summarize_calibration",
]
