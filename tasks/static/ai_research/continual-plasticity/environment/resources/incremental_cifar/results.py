"""Result files and comparison against a reference learner."""

import json
from dataclasses import asdict
from pathlib import Path

from incremental_cifar.session import IncrementRecord, RunResult
from incremental_cifar.spec import ProblemSpec

FORMAT_VERSION = 1
# Index of the ninth increment, the first with 45 classes.
LATE_FROM = 8


def write_result(
    path: Path, result: RunResult, spec: ProblemSpec, learner: str
) -> None:
    """Write one run's result as JSON, replacing any existing file atomically.

    Args:
        path: Destination file; its directory is created when missing.
        result: The run to record.
        spec: The problem the run used, stored so that runs of different
            problems are not compared by mistake.
        learner: The ``module:factory`` reference the run was started with.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "format_version": FORMAT_VERSION,
        "learner": learner,
        "seed": result.seed,
        "spec": asdict(spec),
        "class_order": list(result.class_order),
        "increments": [asdict(item) for item in result.increments],
    }
    partial = path.with_name(path.name + ".partial")
    partial.write_text(
        json.dumps(record, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    partial.replace(path)


def read_result(path: Path) -> tuple[RunResult, dict[str, object]]:
    """Read a file written by :func:`write_result`.

    Args:
        path: The result file.

    Returns:
        The run and the stored problem constants as a plain mapping.

    Raises:
        ValueError: The file has a different format version.
    """
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("format_version") != FORMAT_VERSION:
        raise ValueError(
            f"{path}: unsupported format version {record.get('format_version')!r}"
        )
    increments = tuple(IncrementRecord(**item) for item in record["increments"])
    result = RunResult(record["seed"], tuple(record["class_order"]), increments)
    return result, record["spec"]


def relative_accuracy(result: RunResult, reference: RunResult) -> list[float]:
    """Compare a run with a reference run of the same seed.

    Args:
        result: The run of interest.
        reference: A run of the reference learner with the same seed, hence
            the same class order.

    Returns:
        For each increment, the run's test accuracy minus the reference's,
        in percentage points.

    Raises:
        ValueError: The runs differ in seed, class order or number of
            increments, have no increments, or lack a test accuracy.
    """
    if result.seed != reference.seed or result.class_order != reference.class_order:
        raise ValueError("runs must share a seed and class order")
    if not result.increments or len(result.increments) != len(reference.increments):
        raise ValueError("runs must cover the same, non-zero number of increments")
    differences: list[float] = []
    for ours, theirs in zip(result.increments, reference.increments):
        if ours.test_accuracy is None or theirs.test_accuracy is None:
            raise ValueError(f"increment {ours.index} has no test accuracy")
        differences.append(100.0 * (ours.test_accuracy - theirs.test_accuracy))
    return differences


def summarize(
    pairs: list[tuple[RunResult, RunResult]], late_from: int = LATE_FROM
) -> dict[str, object]:
    """Average test accuracy and relative accuracy over seeds.

    Args:
        pairs: One ``(run, reference run)`` pair per seed. Every pair must
            cover the same number of increments.
        late_from: First increment index of the late window. The default, 8,
            is the ninth increment, the first with 45 classes.

    Returns:
        A mapping with the seeds; the runs' own test accuracy in percent, per
        seed and increment, its mean over seeds per increment, and the mean
        of that curve over every increment; and the same three for relative
        accuracy, in percentage points. ``late_first_index`` repeats
        ``late_from``, and ``late_mean_test_accuracy`` is the mean of the
        runs' own curve over the increments with that index or a higher one,
        or ``None`` when the runs stop before it.

    Raises:
        ValueError: No pairs were given, a seed appears twice, pairs cover
            different numbers of increments, a pair is not comparable, or
            ``late_from`` is negative.
    """
    if late_from < 0:
        raise ValueError("late_from must not be negative")
    if not pairs:
        raise ValueError("at least one pair of runs is required")
    if len({result.seed for result, _ in pairs}) != len(pairs):
        raise ValueError("each seed may appear once")
    curves = [relative_accuracy(result, reference) for result, reference in pairs]
    if len({len(curve) for curve in curves}) != 1:
        raise ValueError("every seed must cover the same increments")
    mean_curve = [sum(values) / len(values) for values in zip(*curves)]
    own = [
        [100.0 * item.test_accuracy for item in result.increments]
        for result, _ in pairs
    ]
    own_curve = [sum(values) / len(values) for values in zip(*own)]
    late = own_curve[late_from:]
    return {
        "format_version": FORMAT_VERSION,
        "seeds": [result.seed for result, _ in pairs],
        "test_accuracy_by_seed": own,
        "test_accuracy_per_increment": own_curve,
        "mean_test_accuracy": sum(own_curve) / len(own_curve),
        "late_first_index": late_from,
        "late_mean_test_accuracy": sum(late) / len(late) if late else None,
        "relative_accuracy_by_seed": curves,
        "relative_accuracy_per_increment": mean_curve,
        "mean_relative_accuracy": sum(mean_curve) / len(mean_curve),
    }
