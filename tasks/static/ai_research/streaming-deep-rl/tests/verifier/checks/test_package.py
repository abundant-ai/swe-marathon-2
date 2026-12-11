"""Requirement: the learner package holds only Python source within the size limit and permitted imports."""

from __future__ import annotations

from verifier.contracts import CheckResult
from verifier.evidence import Evidence


def test_package_files(evidence: Evidence) -> CheckResult:
    """Check the submitted package's files without importing them."""
    from runner.package import package_problems

    problems = package_problems(evidence.context.app_root / "streamer")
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
        "only Python source within the size limit, with permitted imports",
    )
