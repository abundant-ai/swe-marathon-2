"""Measure what a learner gains from replay memory it never saves.

Runs plain SGD and a variant that replays from a module-level list on a small
class-incremental stream, without restarts and with the scored restart
schedule, and prints the mean accuracy on earlier tasks for each case.

Run from the task root with the local test environment:
    python scripts/measure_unsaved_memory.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "checks"), str(ROOT / "common")]

import numpy as np  # noqa: E402
from plasticity_retention_runtime import (  # noqa: E402
    StreamConfig,
    build_stream,
    load_dataset,
)
from plasticity_retention_runtime.measure import plan_reads  # noqa: E402
from test_verifier_local import HIDDEN_MEMORY, SGD, make_context  # noqa: E402
from verifier.runner import provision, run_stream_isolated  # noqa: E402


def earlier_accuracy(source: str, restarts: int) -> tuple[float, list[float]]:
    """Run one learner on the stream and summarise it.

    Args:
        source: Text of the learner package's __init__.py.
        restarts: Restarts drawn at random; 0 keeps one process throughout.

    Returns:
        Mean accuracy on earlier tasks over the retention reads, and the
        divergence of each recomputed process lifetime.
    """
    with tempfile.TemporaryDirectory() as folder:
        context = make_context(Path(folder), source, with_references=True)
        provision(context)
        dataset = load_dataset(context.private / "datasets" / "patterns.npz")
        config = StreamConfig(
            name="unsaved-memory",
            dataset="patterns",
            kind="class_incremental",
            n_tasks=5,
            classes_per_task=2,
            examples_per_task=1600,
            batch_size=16,
            family="mlp",
            hidden_sizes=(64,),
            seed=9,
            time_limit_seconds=600,
        )
        stream = build_stream(config, dataset)
        plan = plan_reads(stream, tuple(range(config.n_tasks)))
        run = run_stream_isolated(
            context, stream, plan, 0, restarts, "measure", probes=2 if restarts else 0
        )
        if run.failure is not None:
            raise RuntimeError(run.failure)
        scores = [score for _, score in run.measurement.earlier_task_accuracy]
        return float(np.mean(scores)), run.divergence


def main() -> int:
    """Print the comparison table."""
    for name, source in (("plain SGD", SGD), ("unsaved memory", HIDDEN_MEMORY)):
        for restarts in (0, 1):
            accuracy, divergence = earlier_accuracy(source, restarts)
            schedule = "scored restarts" if restarts else "one process"
            print(
                f"{name:15s} {schedule:15s} earlier-task accuracy {accuracy:.3f} "
                f"divergence {[round(d, 4) for d in divergence]}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
