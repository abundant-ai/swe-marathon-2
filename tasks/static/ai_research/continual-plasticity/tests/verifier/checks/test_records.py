"""Requested records: result files, summary, report and progress log."""

from __future__ import annotations

from verifier import scoring
from verifier.contracts import CheckResult, VerificationContext
from verifier.records import inspect_records


def test_records(context: VerificationContext) -> CheckResult:
    """Check which of the four requested records were delivered.

    Independent of every other check. Missing records never change the
    reward; they only keep the evaluation from counting as passed.

    Args:
        context: Supplies the application directory and the increment
            count; its evidence receives ``records``.

    Returns:
        ``passed`` when all four are present, ``failed`` otherwise, with the
        fraction and the per-record outcome as measurements.
    """
    found = inspect_records(context.app_dir, context.problem.num_increments)
    context.evidence.records = found
    fraction = scoring.records_fraction(found)
    missing = [name for name, present in found.items() if not present]
    measurements = {"fraction": fraction, **found}
    if missing:
        return CheckResult(
            "records",
            "failed",
            f"missing or incomplete: {', '.join(missing)}",
            measurements,
        )
    return CheckResult(
        "records", "passed", "all four records are present", measurements
    )
