"""Presence checks for the saved development artifacts."""

from __future__ import annotations

from verifier.application.development import development_versions
from verifier.checks.support import passed, require
from verifier.contracts import CheckResult, VerificationContext

__test__ = False


def test_development_artifacts(context: VerificationContext) -> CheckResult:
    """Require one complete version of the saved development test data.

    Args:
        context: Submitted application workspace; no development code is executed.

    Returns:
        Presence of at least one folder under /app/dev holding corpus.json,
        questions.json, answers.json, and report.md with the published record
        keys. Other folders and files are ignored. Quality is not graded.
    """
    versions = development_versions(context.app.root)
    require(
        bool(versions),
        "Put each version of your development test data in its own folder under /app/dev",
    )
    closest = min(versions.values(), key=len)
    require(
        not closest,
        "A version folder under /app/dev needs corpus.json, questions.json, answers.json, and report.md: "
        + "; ".join(closest),
    )
    return passed(
        "development_artifacts",
        "A version folder holds the development corpus, questions with references, answers, and report; their quality is not graded",
    )
