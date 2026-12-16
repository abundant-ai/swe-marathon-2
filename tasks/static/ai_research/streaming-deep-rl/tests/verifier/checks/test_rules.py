"""Requirements: the streaming rules that are checked on the agent state during runs."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence
from verifier.scoring import flags_by_rule


def _from_flags(
    evidence: Evidence, requirement: str, rule: str, clean: str
) -> CheckResult:
    """Turn the tripwire messages for one rule into a check result."""
    messages = flags_by_rule(evidence.outcomes).get(rule, [])
    inspections = sum(
        int(outcome.rule_notes.get("inspections", 0)) for outcome in evidence.outcomes
    )
    measurements = {"games_flagged": len(messages), "inspections": inspections}
    if messages:
        return CheckResult(requirement, "failed", messages[0], measurements)
    if not inspections:
        return CheckResult(
            requirement, "failed", "no state was inspected", measurements
        )
    return CheckResult(requirement, "passed", clean, measurements)


def test_runs_observed(evidence: Evidence) -> CheckResult:
    """Check that the trusted taps stayed in step with the loop, so the rule checks saw real data."""
    return _from_flags(
        evidence,
        "runs_observed",
        "unobserved",
        "the taps agreed with the loop at every inspection",
    )


def test_learns_only_in_update(evidence: Evidence) -> CheckResult:
    """Check that ``act`` changed no large float leaf of the state."""
    return _from_flags(
        evidence,
        "learns_only_in_update",
        "learns_outside_update",
        "act changed no large float leaf",
    )


def test_no_parameter_copy(evidence: Evidence) -> CheckResult:
    """Check that no large float leaf stayed almost perfectly correlated with another through a run."""
    return _from_flags(
        evidence,
        "no_parameter_copy",
        "parameter_copy",
        "no state leaf followed another",
    )


def test_no_stored_experience(evidence: Evidence) -> CheckResult:
    """Check that no state leaf held observations, actions or rewards of earlier steps."""
    return _from_flags(
        evidence,
        "no_stored_experience",
        "stored_experience",
        "no earlier experience found in the state",
    )
