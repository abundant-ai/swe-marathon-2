"""Mandatory condition: late accuracy beats the best supplied system by the margin."""

from __future__ import annotations

from verifier import scoring
from verifier.contracts import CheckResult, EvaluationError, VerificationContext


def test_late_accuracy(context: VerificationContext) -> CheckResult:
    """Compare every seed with its reference run and average the differences.

    Runs only after ``learner_runs`` passed, so every seed has a full set of
    measurements.

    Args:
        context: Supplies outcomes, reference runs and thresholds; its
            evidence receives ``differences``, ``late_mean`` and
            ``early_mean``.

    Returns:
        ``passed`` when the late mean exceeds ``l_best`` by more than the
        margin, ``failed`` otherwise; the measurements hold both means.

    Raises:
        EvaluationError: A seed's class order differs from its reference
            run's, which means the reference was made with another harness.
    """
    config = context.config
    differences: dict[int, tuple[float, ...]] = {}
    for outcome in context.evidence.outcomes:
        reference = context.references[outcome.seed]
        if outcome.class_order != reference.class_order:
            raise EvaluationError(
                f"seed {outcome.seed}: class order differs from the reference run"
            )
        differences[outcome.seed] = scoring.relative_accuracy(
            [item.test_accuracy for item in outcome.increments],
            reference.test_accuracy,
        )
    late, early = scoring.late_and_early_means(differences, config.late_start)
    evidence = context.evidence
    evidence.differences, evidence.late_mean, evidence.early_mean = (
        differences,
        late,
        early,
    )
    measurements = {
        "late_mean": late,
        "early_mean": early,
        "l_best": config.l_best,
        "margin": config.margin,
        "range": config.range,
        "late_start": config.late_start,
    }
    ahead = late - config.l_best
    if scoring.passed(True, late, config.l_best, config.margin):
        return CheckResult(
            "late_accuracy",
            "passed",
            f"late mean is {ahead:+.3f} points against the best supplied system",
            measurements,
        )
    return CheckResult(
        "late_accuracy",
        "failed",
        f"late mean is {ahead:+.3f} points against the best supplied system; "
        f"more than {config.margin:.3f} is required",
        measurements,
    )
