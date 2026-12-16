"""Requirement: the delivered method directory is usable and stands on the installed packages."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_package_files(evidence: Evidence) -> CheckResult:
    """Check the method directory's files and that its preset parses, without executing anything."""
    problems = [*evidence.package, *evidence.preset.problems]
    if problems:
        return CheckResult(
            "package_files",
            "failed",
            "; ".join(problems[:5]),
            {"problems": len(problems)},
        )
    return CheckResult(
        "package_files",
        "passed",
        "method.yaml parses; no link, no oversized content, no copy or shadow of usrl, gymnax or jax",
        {"settings_replaced_by_the_verifier": list(evidence.preset.ignored)},
    )
