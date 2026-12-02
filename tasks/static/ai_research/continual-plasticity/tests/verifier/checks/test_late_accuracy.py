"""The reward's source: late accuracy over all seeds, against the pass mark."""

from __future__ import annotations

from verifier import scoring
from verifier.contracts import CheckResult, EvaluationError, VerificationContext


def test_late_accuracy(context: VerificationContext) -> CheckResult:
    """Average the submission's late accuracy and compare it with the pass mark.

    Runs after ``learner_runs``, whether or not every seed completed. A
    completed seed's curve goes through the same function that produced the
    pass mark from the stored runs. A seed the learner failed counts as a
    late mean of zero, so one failure costs that seed and no other.

    Args:
        context: Supplies outcomes, reference runs, the pass mark and the
            margin; its evidence receives ``late_accuracy`` and
            ``seed_late_means``.

    Returns:
        ``passed`` when ``A_sub >= A_pass - pass_margin``, ``failed``
        otherwise; the measurements hold both accuracies, each seed's late
        mean and the seeds counted as zero.

    Raises:
        EvaluationError: A completed seed's class order differs from its
            reference run's, which means the reference was made with another
            harness; a measured accuracy is not a fraction in [0, 1]; or a
            seed neither completed nor failed through the learner.
    """
    config, evidence = context.config, context.evidence
    curves: dict[int, tuple[float, ...]] = {}
    failed: list[int] = []
    for outcome in evidence.outcomes:
        if outcome.status == "learner_failed":
            failed.append(outcome.seed)
            continue
        if outcome.status != "completed":
            raise EvaluationError(f"seed {outcome.seed} has no outcome to score")
        reference = context.references[outcome.seed]
        if outcome.class_order != reference.class_order:
            raise EvaluationError(
                f"seed {outcome.seed}: class order differs from the reference run"
            )
        curves[outcome.seed] = tuple(item.test_accuracy for item in outcome.increments)
    try:
        by_seed = scoring.submission_seed_means(curves, failed, config.late_start)
        a_sub = scoring.mean_over_seeds(by_seed)
        outcome_score = scoring.score(
            True, not failed, a_sub, evidence.pass_mark.accuracy, config.pass_margin
        )
    except ValueError as error:
        raise EvaluationError(f"measured accuracies are unusable: {error}") from error
    evidence.late_accuracy, evidence.seed_late_means = a_sub, by_seed
    a_pass = evidence.pass_mark.accuracy
    measurements = {
        "a_sub": a_sub,
        "a_pass": a_pass,
        "pass_margin": config.pass_margin,
        "late_start": config.late_start,
        "seed_late_means": {str(seed): mean for seed, mean in by_seed.items()},
        "seeds_counted_as_zero": [str(seed) for seed in failed],
        "pass_seed_late_means": {
            str(seed): mean for seed, mean in evidence.pass_mark.by_seed.items()
        },
    }
    summary = (
        f"late accuracy is {a_sub:.3f} percent, {a_sub - a_pass:+.3f} points "
        f"against the pass system's {a_pass:.3f}"
    )
    if failed:
        summary += f"; {len(failed)} of {len(by_seed)} seeds failed and count as 0"
    if outcome_score.reaches_pass_mark:
        return CheckResult("late_accuracy", "passed", summary, measurements)
    return CheckResult(
        "late_accuracy",
        "failed",
        f"{summary}; at most {config.pass_margin:.3f} below is allowed",
        measurements,
    )
