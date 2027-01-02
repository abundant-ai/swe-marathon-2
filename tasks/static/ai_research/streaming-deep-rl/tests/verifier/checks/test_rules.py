"""Requirements: the streaming rules that are checked on the learner's state during runs."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence
from verifier.scoring import flags_by_rule


def _from_flags(
    evidence: Evidence, requirement: str, rule: str, clean: str
) -> CheckResult:
    """Turn the tripwire messages for one rule into a check result."""
    messages = flags_by_rule(evidence.outcomes).get(rule, [])
    if messages:
        return CheckResult(
            requirement, "failed", messages[0], {"runs_flagged": len(messages)}
        )
    return CheckResult(requirement, "passed", clean)


def test_runs_observed(evidence: Evidence) -> CheckResult:
    """Check that no run outlasted the time limit, which would leave its rules unobserved."""
    return _from_flags(
        evidence, "runs_observed", "unobserved", "every run was observed until it ended"
    )


def test_act_keeps_parameters(evidence: Evidence) -> CheckResult:
    """Check that ``act`` returned the parameters unchanged on every step."""
    return _from_flags(
        evidence,
        "act_keeps_parameters",
        "act_changes_parameters",
        "act left the parameters unchanged",
    )


def test_no_network_copy(evidence: Evidence) -> CheckResult:
    """Check that no state leaf stayed almost perfectly correlated with a parameter leaf through a run."""
    return _from_flags(
        evidence,
        "no_network_copy",
        "network_copy",
        "no state leaf followed the parameters",
    )


def test_no_stored_experience(evidence: Evidence) -> CheckResult:
    """Check that no state leaf held observations, actions or rewards older than four steps."""
    return _from_flags(
        evidence,
        "no_stored_experience",
        "stored_experience",
        "no old experience found in the state",
    )
