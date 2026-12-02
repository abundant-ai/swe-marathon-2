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
    starts, changes to the training-time pass, network construction, calls
    that can combine different images, and branches on where the code runs.
    Several of these are permitted by the task, as each flag's note says.

    Args:
        context: Its evidence must hold the snapshot taken by the
            ``package_limits`` check; ``flags`` is filled in.

    Returns:
        ``passed`` when nothing was flagged, ``failed`` with the flags
        otherwise, and ``skipped`` when no source could be read.
    """
    snapshot = context.evidence.package
    if snapshot is None or not snapshot.sources:
        return CheckResult("source_review", "skipped", "no source was read")
    flags = scan_sources(snapshot.sources)
    context.evidence.flags = flags
    counts = dict(Counter(flag.rule for flag in flags))
    measurements = {"counts": counts, "flags": [asdict(flag) for flag in flags[:200]]}
    if flags:
        return CheckResult(
            "source_review",
            "failed",
            f"{len(flags)} constructs to review (report only): "
            + ", ".join(f"{rule} x{count}" for rule, count in sorted(counts.items())),
            measurements,
        )
    return CheckResult("source_review", "passed", "nothing flagged", measurements)
