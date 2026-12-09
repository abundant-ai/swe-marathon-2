"""The reward formula, as pure functions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from statistics import fmean

from verifier.contracts import RunOutcome, TaskPlan

GAP_LOW, GAP_HIGH = -1.0, 1.0


def run_score(outcome: RunOutcome) -> float:
    """Return the score a run contributes to its task's mean.

    A failed run counts as one whole floor-to-ceiling gap below the floor, and
    a completed run as its measured score but never less than that, so
    failing is never better than finishing.
    """
    task = outcome.plan.task
    lowest = task.floor - (task.ceiling - task.floor)
    return lowest if outcome.score is None else max(outcome.score, lowest)


def gap_closed(task: TaskPlan, scores: Iterable[float]) -> float:
    """Fraction of the floor-to-ceiling gap closed on one task.

    Args:
        task: The task with its floor and ceiling.
        scores: One score per run of the submission on this task.

    Returns:
        ``(mean score - floor) / (ceiling - floor)`` clipped to ``[-1, 1]``.
    """
    fraction = (fmean(scores) - task.floor) / (task.ceiling - task.floor)
    return min(GAP_HIGH, max(GAP_LOW, fraction))


def performance(outcomes: Iterable[RunOutcome]) -> dict[str, float]:
    """Aggregate run outcomes into per-task gaps and per-family means.

    Args:
        outcomes: Every planned run; the set of tasks and runs is fixed by the
            plan, so failed runs still count. Runs of unscored tasks are ignored.

    Returns:
        ``gap/<task>`` for each task, ``family/<name>`` for each family present
        and ``performance``, the mean of the family means floored at zero. A family
        without tasks in this evaluation is left out.
    """
    by_task: dict[str, list[RunOutcome]] = {}
    for outcome in outcomes:
        if outcome.plan.task.scored:
            by_task.setdefault(outcome.plan.task.name, []).append(outcome)
    metrics: dict[str, float] = {}
    families: dict[str, list[float]] = {}
    for name, runs in by_task.items():
        task = runs[0].plan.task
        gap = gap_closed(task, [run_score(run) for run in runs])
        metrics[f"gap/{name}"] = gap
        families.setdefault(task.family, []).append(gap)
    for family, gaps in families.items():
        metrics[f"family/{family}"] = fmean(gaps)
    metrics["performance"] = max(
        0.0, fmean(metrics[f"family/{family}"] for family in families)
    )
    return metrics


def standard_error(outcomes: Iterable[RunOutcome]) -> float:
    """Estimate the standard error of ``performance`` from the run-to-run spread.

    Args:
        outcomes: Every planned run.

    Returns:
        The standard error of the mean of the family means, treating runs of a
        task as independent and ignoring the clipping of gaps. Zero when a
        task has a single run.
    """
    by_task: dict[str, list[RunOutcome]] = {}
    for outcome in outcomes:
        if outcome.plan.task.scored:
            by_task.setdefault(outcome.plan.task.name, []).append(outcome)
    families: dict[str, list[float]] = {}
    for runs in by_task.values():
        task = runs[0].plan.task
        gaps = [
            (run_score(run) - task.floor) / (task.ceiling - task.floor) for run in runs
        ]
        mean = fmean(gaps)
        variance = (
            sum((gap - mean) ** 2 for gap in gaps) / (len(gaps) - 1) / len(gaps)
            if len(gaps) > 1
            else 0.0
        )
        families.setdefault(task.family, []).append(variance)
    total = (
        sum(sum(variances) / len(variances) ** 2 for variances in families.values())
        / len(families) ** 2
    )
    return total**0.5


def task_details(
    outcomes: Iterable[RunOutcome],
) -> dict[str, dict[str, float | str | int]]:
    """Report each task's reference points, mean score and unclipped gap fraction.

    Args:
        outcomes: Every planned run.

    Returns:
        Per task: family, floor, ceiling, random score, mean of the run scores,
        number of runs, number of failed runs, and ``gap_unclipped``, the gap
        fraction before clipping.
    """
    by_task: dict[str, list[RunOutcome]] = {}
    for outcome in outcomes:
        if outcome.plan.task.scored:
            by_task.setdefault(outcome.plan.task.name, []).append(outcome)
    details: dict[str, dict[str, float | str | int]] = {}
    for name, runs in by_task.items():
        task = runs[0].plan.task
        mean = fmean(run_score(run) for run in runs)
        details[name] = {
            "family": task.family,
            "floor": task.floor,
            "ceiling": task.ceiling,
            "random": task.random,
            "mean_score": mean,
            "runs": len(runs),
            "failed_runs": sum(1 for run in runs if run.failure),
            "gap_unclipped": (mean - task.floor) / (task.ceiling - task.floor),
        }
    return details


def reward(
    performance_value: float,
    mandatory_passed: bool,
    report_complete: bool,
    report_discount: float,
) -> float:
    """Combine performance with the mandatory conditions and the report.

    Args:
        performance_value: Output of ``performance`` in ``[0, 1]``.
        mandatory_passed: Whether every mandatory check passed.
        report_complete: Whether the research record meets its requirements.
        report_discount: Fraction of the reward withheld for an incomplete record.

    Returns:
        Zero when a mandatory check failed; otherwise performance, reduced by
        ``report_discount`` when the record is incomplete.
    """
    if not mandatory_passed:
        return 0.0
    return performance_value * (1.0 if report_complete else 1.0 - report_discount)


def flags_by_rule(outcomes: Iterable[RunOutcome]) -> Mapping[str, list[str]]:
    """Collect tripwire messages across runs, keyed by rule."""
    collected: dict[str, list[str]] = {}
    for outcome in outcomes:
        for rule, message in outcome.rule_flags.items():
            collected.setdefault(rule, []).append(
                f"{outcome.plan.task.name} seed {outcome.plan.seed}: {message}"
            )
    return collected
