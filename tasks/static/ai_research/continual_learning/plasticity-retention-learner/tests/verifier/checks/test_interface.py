"""The learner follows the interface, network, checkpoint, and resume contract."""

from __future__ import annotations

from plasticity_retention_runtime.measure import plan_reads

from verifier.contracts import CandidateFailure, CheckResult, VerificationContext
from verifier.panel import contract_stream, panel_template
from verifier.runner import provision, run_stream_isolated

RESUME_TOLERANCE = 0.10
RESUME_RESTARTS = 12


def test_interface(context: VerificationContext) -> CheckResult:
    """Run the learner on a short stream with restarts and validate every save.

    Covers the package and class being importable, observe and save working,
    saved files holding the fixed network within the state allowance, and
    load continuing in a new process.

    Args:
        context: The evaluation's paths, worker user, and device.

    Returns:
        "passed" when the whole stream completes and every planned read
        succeeds; otherwise "failed" with the reason.
    """
    try:
        provision(context)
    except CandidateFailure as failure:
        return CheckResult("interface", "failed", str(failure))
    stream = contract_stream(like=panel_template(context.private))
    tasks = tuple(range(stream.config.n_tasks))
    plan = plan_reads(stream, tasks)
    run = run_stream_isolated(
        context, stream, plan, seed=0, restarts=2, label="interface"
    )
    if run.failure is not None:
        return CheckResult("interface", "failed", run.failure)
    if len(run.measurement.current_task_accuracy) != len(tasks):
        return CheckResult("interface", "failed", "Not every planned read was taken")
    return CheckResult(
        "interface",
        "passed",
        "The learner ran, saved the fixed network within its allowance, and resumed.",
        {"restarts": float(run.restarts)},
    )


def mean_current(run_measurement: dict[int, float]) -> float:
    """Return the mean accuracy over measured tasks, or 0 when none was measured."""
    return sum(run_measurement.values()) / max(1, len(run_measurement))


def test_resume(context: VerificationContext) -> CheckResult:
    """Compare an uninterrupted run with one restored in a new process many times.

    A learner that keeps knowledge outside its checkpoint behaves differently
    when its process is replaced. Both runs use the same stream and seed.

    Args:
        context: The evaluation's paths, worker user, and device.

    Returns:
        "passed" when both runs complete and their mean accuracy on the
        current task and on earlier tasks each differ by at most
        RESUME_TOLERANCE; otherwise "failed".
    """
    stream = contract_stream(seed=1, like=panel_template(context.private))
    tasks = tuple(range(stream.config.n_tasks))
    plan = plan_reads(stream, tasks)
    whole = run_stream_isolated(
        context, stream, plan, seed=0, restarts=0, label="resume-whole"
    )
    every = run_stream_isolated(
        context,
        stream,
        plan,
        seed=0,
        restarts=RESUME_RESTARTS,
        label="resume-restarted",
    )
    for run in (whole, every):
        if run.failure is not None:
            return CheckResult("resume", "failed", run.failure)
    current_gap = abs(
        mean_current(whole.measurement.current_task_accuracy)
        - mean_current(every.measurement.current_task_accuracy)
    )
    earlier_whole = [score for _, score in whole.measurement.earlier_task_accuracy]
    earlier_every = [score for _, score in every.measurement.earlier_task_accuracy]
    earlier_gap = abs(
        sum(earlier_whole) / max(1, len(earlier_whole))
        - sum(earlier_every) / max(1, len(earlier_every))
    )
    metrics = {
        "current_gap": current_gap,
        "earlier_gap": earlier_gap,
        "restarts": float(every.restarts),
    }
    if max(current_gap, earlier_gap) > RESUME_TOLERANCE:
        return CheckResult(
            "resume",
            "failed",
            "A restored learner does not continue as an uninterrupted one",
            metrics,
        )
    return CheckResult(
        "resume",
        "passed",
        "A restored learner continues as an uninterrupted one.",
        metrics,
    )
