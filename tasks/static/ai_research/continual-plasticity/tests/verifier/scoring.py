"""The reward, as pure functions of measured accuracies.

For a set of runs, ``A`` is the mean, over the evaluation seeds and over the
late increments, of test accuracy in percent (0 to 100) on the private test
images. ``A_sub`` comes from the submission's runs and ``A_pass`` from the
stored runs of the pass system on the same seeds.

    reward = package_ok * A_sub / 100
    passed = package_ok and every seed completed
             and A_sub >= A_pass - pass_margin

A seed the learner failed (a crash, unusable weights, the time limit) counts
as a late accuracy of zero for that seed and the other seeds still count, so
``A_sub`` is always a mean over all evaluation seeds. Nothing else scales the
reward. A submission whose package breaks the limits has reward exactly zero.

This module imports nothing but the standard library, so the packager and
the calibration scripts can compute ``A`` with :func:`late_accuracy` and
validate a pass mark with :func:`check_pass_mark` and
:func:`check_pass_margin`, and get bit-for-bit the grader's numbers.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

__all__ = [
    "TOP_ACCURACY",
    "Score",
    "check_pass_margin",
    "check_pass_mark",
    "late_accuracy",
    "mean_over_seeds",
    "score",
    "seed_late_means",
    "submission_seed_means",
]

TOP_ACCURACY = 100.0


@dataclass(frozen=True)
class Score:
    """The outcome of one evaluation.

    Attributes:
        reward: ``A_sub / 100`` when the package limits hold, otherwise zero.
        passed: Whether the package limits hold, every seed completed and
            the pass mark is reached.
        reaches_pass_mark: Whether ``A_sub >= A_pass - pass_margin``; false
            when the package limits failed.
    """

    reward: float
    passed: bool
    reaches_pass_mark: bool


def seed_late_means(
    curves: Mapping[int, Sequence[float]], late_start: int
) -> dict[int, float]:
    """Average each seed's late-increment accuracy, in percent.

    Args:
        curves: Test accuracy as a fraction in [0, 1] per increment for each
            seed, which is the unit the harness records; every seed covers
            the same increments.
        late_start: Zero-based index of the first late increment.

    Returns:
        Per seed, 100 times the mean accuracy over increments from
        ``late_start`` on.

    Raises:
        ValueError: There are no seeds, seeds differ in length, no increment
            is late, or an accuracy is not a fraction in [0, 1].
    """
    if not curves or len({len(curve) for curve in curves.values()}) != 1:
        raise ValueError("every seed must cover the same increments")
    means: dict[int, float] = {}
    for seed, curve in curves.items():
        late = list(curve[late_start:])
        if not late:
            raise ValueError("no increment is late")
        if not all(math.isfinite(value) and 0.0 <= value <= 1.0 for value in late):
            raise ValueError(f"seed {seed} has an accuracy outside [0, 1]")
        means[seed] = math.fsum(100.0 * value for value in late) / len(late)
    return means


def late_accuracy(curves: Mapping[int, Sequence[float]], late_start: int) -> float:
    """Compute ``A`` for a set of runs.

    The submission and the pass system go through this one function, so
    equal curves give exactly equal values.

    Args:
        curves: Test accuracy as a fraction in [0, 1] per increment for each
            seed.
        late_start: Zero-based index of the first late increment.

    Returns:
        The mean over seeds of :func:`seed_late_means`, in percent. Every
        seed has the same number of late increments, so this is also the
        mean over all seeds and late increments.

    Raises:
        ValueError: As for :func:`seed_late_means`.
    """
    return mean_over_seeds(seed_late_means(curves, late_start))


def submission_seed_means(
    curves: Mapping[int, Sequence[float]],
    failed_seeds: Sequence[int],
    late_start: int,
) -> dict[int, float]:
    """Give every evaluation seed of a submission its late mean, in percent.

    A seed the learner failed counts as zero, whatever increments it
    finished before failing.

    Args:
        curves: Test accuracy as a fraction in [0, 1] per increment for each
            seed that completed.
        failed_seeds: Seeds the learner failed; none of them is in ``curves``.
        late_start: Zero-based index of the first late increment.

    Returns:
        Per seed, :func:`seed_late_means` for a completed seed and 0.0 for a
        failed one. Averaged by :func:`mean_over_seeds`, this is ``A_sub``.

    Raises:
        ValueError: There is no seed at all, a seed is both completed and
            failed or listed twice, or :func:`seed_late_means` rejects the
            completed curves.
    """
    failed = list(failed_seeds)
    if len(set(failed)) != len(failed) or set(failed) & set(curves):
        raise ValueError("a seed is listed twice or is both completed and failed")
    if not curves and not failed:
        raise ValueError("there are no seeds")
    means = seed_late_means(curves, late_start) if curves else {}
    return {**means, **dict.fromkeys(failed, 0.0)}


def mean_over_seeds(means: Mapping[int, float]) -> float:
    """Average per-seed late means the way :func:`late_accuracy` does.

    Args:
        means: Late mean in percent per seed; not empty.

    Returns:
        The mean over seeds, summed in seed order. For the means of
        :func:`seed_late_means` this equals :func:`late_accuracy` exactly.

    Raises:
        ValueError: ``means`` is empty.
    """
    if not means:
        raise ValueError("there are no seeds")
    return math.fsum(means[seed] for seed in sorted(means)) / len(means)


def check_pass_mark(a_pass: float) -> None:
    """Require a pass mark that a submission can both miss and reach.

    Args:
        a_pass: ``A`` of the pass system, in percent.

    Raises:
        ValueError: Unless ``0 < a_pass < 100``.
    """
    if not (math.isfinite(a_pass) and 0.0 < a_pass < TOP_ACCURACY):
        raise ValueError(
            f"the pass system's late accuracy must be above 0 and below 100, "
            f"got {a_pass!r}"
        )


def check_pass_margin(a_pass: float, pass_margin: float) -> None:
    """Require a margin that leaves a pass mark a submission can miss.

    With a margin of ``a_pass`` or more, ``a_pass - pass_margin`` is zero or
    negative and every submission that completes its seeds would pass.

    Args:
        a_pass: ``A`` of the pass system, in percent.
        pass_margin: Points below ``a_pass`` that still pass.

    Raises:
        ValueError: Unless ``0 <= pass_margin < a_pass``.
    """
    if not (math.isfinite(pass_margin) and pass_margin >= 0.0):
        raise ValueError(f"pass margin must not be negative, got {pass_margin!r}")
    if not pass_margin < a_pass:
        raise ValueError(
            f"pass margin {pass_margin!r} must be below the pass system's late "
            f"accuracy {a_pass!r}, or nothing could fail to reach the pass mark"
        )


def score(
    package_ok: bool,
    all_seeds_completed: bool,
    a_sub: float | None,
    a_pass: float,
    pass_margin: float,
) -> Score:
    """Turn the package gate, the runs and the late accuracies into the outcome.

    The only place the reward and ``passed`` are computed; both read the
    same ``a_sub``.

    Args:
        package_ok: Whether a package was delivered within the limits.
        all_seeds_completed: Whether every evaluation seed completed. A
            failed seed already counts as zero inside ``a_sub``; this only
            enters ``passed``.
        a_sub: ``A`` of the submission in percent, over all evaluation
            seeds; ignored, and allowed to be ``None``, when ``package_ok``
            is false.
        a_pass: ``A`` of the pass system in percent.
        pass_margin: Points below ``a_pass`` that still pass; not negative
            and below ``a_pass``.

    Returns:
        The reward and the pass decision.

    Raises:
        ValueError: ``a_pass`` fails :func:`check_pass_mark`, the margin
            fails :func:`check_pass_margin`, or the package gate holds and
            ``a_sub`` is not in [0, 100].
    """
    check_pass_mark(a_pass)
    check_pass_margin(a_pass, pass_margin)
    if not package_ok:
        return Score(reward=0.0, passed=False, reaches_pass_mark=False)
    if a_sub is None or not (math.isfinite(a_sub) and 0.0 <= a_sub <= TOP_ACCURACY):
        raise ValueError(f"late accuracy must lie in [0, 100], got {a_sub!r}")
    reaches = a_sub >= a_pass - pass_margin
    return Score(
        reward=a_sub / TOP_ACCURACY,
        passed=reaches and all_seeds_completed,
        reaches_pass_mark=reaches,
    )
