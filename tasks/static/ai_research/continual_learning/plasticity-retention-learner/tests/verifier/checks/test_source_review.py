"""A reviewer reads the learner's source and finds no kept examples or class statistics."""

from __future__ import annotations

import dataclasses

from verifier.contracts import CheckResult, VerificationContext
from verifier.judging.executed import prune
from verifier.judging.review import (
    JUDGE_MODEL,
    PROMPT_SHA256,
    REVIEWS,
    SCHEMA_SHA256,
    collect_source,
    derive_verdict,
    live_reviewer,
    other_files,
    payload,
)
from verifier.runner import executed_lines


def test_source_review(context: VerificationContext) -> CheckResult:
    """Have the reviewer list the learner's persistent state and decide from it.

    Args:
        context: The evaluation's paths. Its source_reviewer, when set,
            replaces the live model call.

    Returns:
        "failed" when the package holds a file the reviewer cannot read or
        the review lists per-example or unclear state; otherwise "passed".
        The reviewer reads the source without the code that ran in none of
        the learner processes of this evaluation, where that record can be
        trusted; the note under "line_record" says whether it was.
        A review that blocks is repeated twice and the majority of the
        three decides. The details hold the deciding review.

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
    files, line_record = prune(collect_source(context.submission), executed_lines())
    reviewer = context.source_reviewer or live_reviewer()
    message = payload(files)
    reviews = [reviewer(message)]
    verdicts = [derive_verdict(reviews[0], files)]
    if verdicts[0].keeps_examples:
        # One reading that blocks is checked by two more; the majority decides.
        for _ in range(REVIEWS - 1):
            reviews.append(reviewer(message))
            verdicts.append(derive_verdict(reviews[-1], files))
    blocked = sum(verdict.keeps_examples for verdict in verdicts)
    decisive = next(
        index
        for index, verdict in enumerate(verdicts)
        if verdict.keeps_examples == (2 * blocked > len(verdicts))
    )
    details = {
        "model": JUDGE_MODEL,
        "prompt_sha256": PROMPT_SHA256,
        "schema_sha256": SCHEMA_SHA256,
        "line_record": line_record,
        "reviews": len(verdicts),
        "blocking_reviews": blocked,
        "state": [entry.model_dump() for entry in reviews[decisive].state],
        **dataclasses.asdict(verdicts[decisive]),
    }
    if 2 * blocked > len(verdicts):
        return CheckResult(
            "source_review",
            "failed",
            "The learner keeps examples, class statistics, class-specific weights "
            "or weights it does not train",
            details=details,
        )
    return CheckResult(
        "source_review",
        "passed",
        "The learner keeps no examples, class statistics, class-specific or "
        "untrained weights.",
        details=details,
    )
