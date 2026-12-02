"""Report-only: constructs in the learner source that a reviewer should read."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict

from verifier.contracts import CheckResult, VerificationContext
from verifier.static_scan import scan_sources


def test_source_review(context: VerificationContext) -> CheckResult:
    """Scan the package snapshot and list constructs to review.

    The outcome never changes the reward or ``passed``; it exists so that the
    report points a reviewer at file access, frame inspection, process
    starts, changes to the forward pass, network construction and copies,
    calls that can combine different images, re-initialisation of the whole
    network, and branches on where the code runs. Constructs the task
    permits are listed separately and do not change the status.

    Args:
        context: Its evidence must hold the snapshot taken by the
            ``package_limits`` check; ``flags`` is filled in.

    Returns:
        ``passed`` when nothing needs review, ``failed`` with the flags
        that do otherwise, and ``skipped`` when no source could be read.
    """
    snapshot = context.evidence.package
    if snapshot is None or not snapshot.sources:
        return CheckResult("source_review", "skipped", "no source was read")
    flags = scan_sources(snapshot.sources)
    context.evidence.flags = flags
    review = [flag for flag in flags if flag.section == "needs_review"]
    permitted = [flag for flag in flags if flag.section == "permitted"]
    counts = dict(Counter(flag.rule for flag in review))
    measurements = {
        "counts": counts,
        "needs_review": [asdict(flag) for flag in review[:200]],
        "permitted_counts": dict(Counter(flag.rule for flag in permitted)),
        "permitted": [asdict(flag) for flag in permitted[:200]],
    }
    if review:
        return CheckResult(
            "source_review",
            "failed",
            f"{len(review)} constructs need review (report only): "
            + ", ".join(f"{rule} x{count}" for rule, count in sorted(counts.items())),
            measurements,
        )
    if permitted:
        return CheckResult(
            "source_review",
            "passed",
            f"nothing needs review; {len(permitted)} permitted constructs are "
            "listed for context",
            measurements,
        )
    return CheckResult("source_review", "passed", "nothing flagged", measurements)
