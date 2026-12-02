"""Gate: the delivered package stays inside the published limits."""

from __future__ import annotations

from verifier.contracts import CheckResult, VerificationContext
from verifier.package_limits import (
    PackageLimits,
    compressed_size,
    limit_violations,
    read_package,
)

LIMITS = PackageLimits()


def test_package_limits(context: VerificationContext) -> CheckResult:
    """Read ``<app>/learner`` once and apply the size and file-type limits.

    Run first by ``verify``. Stores the snapshot in the context's evidence so
    that later checks scan and run exactly the bytes measured here.

    Args:
        context: Supplies the application directory; its evidence receives
            ``package``, ``compressed_bytes`` and ``package_violations``.

    Returns:
        ``passed`` when the package holds only regular Python source files
        within both size limits, otherwise ``failed`` with every violation.
    """
    snapshot = read_package(context.app_dir / "learner", LIMITS)
    compressed = compressed_size(snapshot.sources) if snapshot.complete else None
    violations = limit_violations(snapshot, compressed, LIMITS)
    evidence = context.evidence
    evidence.package = snapshot
    evidence.compressed_bytes = compressed
    evidence.package_violations = violations
    measurements = {
        "files": sum(1 for entry in snapshot.entries if entry.kind == "file"),
        "total_bytes": sum(e.size for e in snapshot.entries if e.kind == "file"),
        "compressed_bytes": compressed,
        "max_total_bytes": LIMITS.max_total_bytes,
        "max_compressed_bytes": LIMITS.max_compressed_bytes,
        "compressed_allowance_bytes": LIMITS.compressed_allowance_bytes,
        "ignored": list(snapshot.ignored),
        "violations": list(violations),
    }
    if violations:
        return CheckResult(
            "package_limits", "failed", "; ".join(violations[:5]), measurements
        )
    return CheckResult(
        "package_limits", "passed", "the package is within its limits", measurements
    )
