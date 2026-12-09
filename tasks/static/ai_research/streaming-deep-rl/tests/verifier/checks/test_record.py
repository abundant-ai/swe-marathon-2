"""Requirement: the research report and experiment records are delivered."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence
from verifier.package_scan import record_problems


def test_research_record(evidence: Evidence) -> CheckResult:
    """Check the report's state inventory and development tasks and the logged results behind its table."""
    keys = tuple(
        sorted({key for outcome in evidence.outcomes for key in outcome.state_keys})
    )
    config = evidence.context.config
    problems = record_problems(
        evidence.context.app_root, keys, config.development, config.full_steps
    )
    if problems:
        return CheckResult("research_record", "failed", "; ".join(problems))
    return CheckResult(
        "research_record",
        "passed",
        "report lists the state and development tasks; logged results cover both learners",
    )
