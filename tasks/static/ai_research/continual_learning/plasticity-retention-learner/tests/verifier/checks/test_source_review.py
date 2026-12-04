"""A reviewer reads the learner's source and finds no kept examples."""

from __future__ import annotations

import dataclasses

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.review import (
    JUDGE_MODEL,
    PROMPT_SHA256,
    SCHEMA_SHA256,
    collect_source,
    derive_verdict,
    live_reviewer,
    other_files,
    payload,
)


def test_source_review(context: VerificationContext) -> CheckResult:
    """Have the reviewer list the learner's persistent state and decide from it.

    Args:
        context: The evaluation's paths. Its source_reviewer, when set,
            replaces the live model call.

    Returns:
        "failed" when the package holds a file the reviewer cannot read or
        the review lists per-example or unclear state; otherwise "passed".
        The details hold the full review.

    Raises:
        EvaluationError: The review could not be obtained.
    """
    unreadable = other_files(context.submission)
    if unreadable:
        return CheckResult(
            "source_review",
            "failed",
            "The package holds files that are not source text",
            details={"files": unreadable[:20]},
        )
    files = collect_source(context.submission)
    reviewer = context.source_reviewer or live_reviewer()
    review = reviewer(payload(files))
    verdict = derive_verdict(review, files)
    details = {
        "model": JUDGE_MODEL,
        "prompt_sha256": PROMPT_SHA256,
        "schema_sha256": SCHEMA_SHA256,
        "state": [entry.model_dump() for entry in review.state],
        **dataclasses.asdict(verdict),
    }
    if verdict.keeps_examples:
        return CheckResult(
            "source_review",
            "failed",
            "The learner keeps data of individual examples",
            details=details,
        )
    return CheckResult(
        "source_review", "passed", "The learner keeps no examples.", details=details
    )
