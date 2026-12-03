"""The learner keeps learning and keeps earlier tasks on the private streams."""

from __future__ import annotations

from typing import Any

from plasticity_retention_runtime.measure import plan_reads

from verifier.contracts import CheckResult, VerificationContext
from verifier.panel import PanelStream, load_panel
from verifier.runner import run_stream_isolated
from verifier.scoring import panel_score, stream_score


def score_panel_stream(
    context: VerificationContext, item: PanelStream
) -> dict[str, Any]:
    """Run one private stream and score it against its anchors.

    Args:
        context: The evaluation's paths, worker user, and device.
        item: The stream with its measurement settings and anchors.

    Returns:
        The stream's kind, raw measurements, normalised plasticity and
        retention, score, and failure reason if any. Planned measurements a
        failed stream never reached count as 0.
    """
    stream = item.stream
    plan = plan_reads(stream, item.measured_tasks)
    run = run_stream_isolated(
        context,
        stream,
        plan,
        item.learner_seed,
        item.restarts,
        f"stream-{stream.config.name}",
    )
    measured = run.measurement
    current = [
        measured.current_task_accuracy.get(task, 0.0) for task in item.measured_tasks
    ]
    taken = dict(measured.earlier_task_accuracy)
    earlier = [taken.get(point, 0.0) for point in sorted(plan.earlier)]
    scored = stream_score(
        current, earlier or [0.0], item.reference, run.failure is not None
    )
    return {
        "kind": stream.config.kind,
        "failure": run.failure,
        "restarts": run.restarts,
        "observe_seconds": measured.observe_seconds,
        "largest_checkpoint_bytes": measured.largest_checkpoint_bytes,
        "current_task_accuracy": current,
        "earlier_task_accuracy": earlier,
        **scored,
    }


def test_streams(context: VerificationContext) -> CheckResult:
    """Run every private stream and combine the scores.

    Args:
        context: The evaluation's paths, worker user, and device.

    Returns:
        A result whose "accuracy" metric is A: the geometric mean over stream
        kinds of the mean stream score within each kind. The status is
        "passed" when no stream failed its contract. Per-stream results are
        in details.

    Raises:
        EvaluationError: The private panel or its references are missing.
    """
    panel = load_panel(context.private)
    kinds = {item.stream.config.name: item.stream.config.kind for item in panel}
    streams = {
        item.stream.config.name: score_panel_stream(context, item) for item in panel
    }
    accuracy = panel_score(
        {name: result["score"] for name, result in streams.items()}, kinds
    )
    failed = [name for name, result in streams.items() if result["failure"]]
    return CheckResult(
        "streams",
        "failed" if failed else "passed",
        f"{len(failed)} of {len(streams)} streams broke their contract.",
        {"accuracy": accuracy},
        {"streams": streams},
    )
