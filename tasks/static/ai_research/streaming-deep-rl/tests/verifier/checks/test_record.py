"""Requirement: the research report and the experiment scripts are delivered."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence
from verifier.package_scan import record_problems


def test_research_record(evidence: Evidence) -> CheckResult:
    """Check the report's results table, state inventory and configuration, and that experiments exist."""
    keys = tuple(
        sorted({key for outcome in evidence.outcomes for key in outcome.state_keys})
    )
    problems = record_problems(
        evidence.context.app_root,
        keys,
        evidence.context.config.games,
        evidence.preset.common_keys,
    )
    if problems:
        return CheckResult("research_record", "failed", "; ".join(problems))
    return CheckResult(
        "research_record",
        "passed",
        "report has the results table, the state inventory and the configuration",
        {"state_keys": list(keys)},
    )
