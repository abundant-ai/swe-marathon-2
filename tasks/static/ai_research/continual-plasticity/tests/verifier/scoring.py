"""The reward, as pure functions of measured accuracies.

For evaluation seed ``s`` and increment ``k``, ``D(s, k)`` is 100 times the
submission's test accuracy minus the reference run's for the same seed, both
on the private test images. ``L`` is the mean of ``D`` over all seeds and the
late increments, ``E`` the mean over the early ones.

    performance = clip((L - l_best - margin) / range, 0, 1)
    reward      = gates * performance * (0.9 + 0.1 * records)
    passed      = gates and L - l_best > margin
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

RECORDS_WEIGHT = 0.1


def relative_accuracy(
    submitted: Sequence[float], reference: Sequence[float]
) -> tuple[float, ...]:
    """Compute ``D`` for one seed.

    Args:
        submitted: Test accuracy in [0, 1] per increment for the submission.
        reference: Test accuracy in [0, 1] per increment for the reference
            system's run of the same seed.

    Returns:
        Per increment, the difference in percentage points.

    Raises:
        ValueError: The sequences are empty or differ in length.
    """
    if not submitted or len(submitted) != len(reference):
        raise ValueError("runs must cover the same, non-zero number of increments")
    return tuple(100.0 * (ours - theirs) for ours, theirs in zip(submitted, reference))


def late_and_early_means(
    differences: Mapping[int, Sequence[float]], late_start: int
) -> tuple[float, float | None]:
    """Average ``D`` over the late and over the early increments of all seeds.

    Args:
        differences: ``D`` per increment for each seed; every seed covers the
            same increments.
        late_start: Zero-based index of the first late increment.

    Returns:
        ``(L, E)``. ``E`` is ``None`` when ``late_start`` is zero.

    Raises:
        ValueError: There are no seeds, seeds differ in length, or no
            increment is late.
    """
    curves = list(differences.values())
    if not curves or len({len(curve) for curve in curves}) != 1:
        raise ValueError("every seed must cover the same increments")
    late = [value for curve in curves for value in curve[late_start:]]
    early = [value for curve in curves for value in curve[:late_start]]
    if not late:
        raise ValueError("no increment is late")
    return sum(late) / len(late), (sum(early) / len(early) if early else None)


def performance(late_mean: float, l_best: float, margin: float, span: float) -> float:
    """Map the late mean to credit in [0, 1].

    Args:
        late_mean: ``L`` in percentage points.
        l_best: Late mean of the best supplied system on the same seeds.
        margin: Points above ``l_best`` that earn nothing.
        span: Points above ``l_best + margin`` at which credit reaches one;
            positive.

    Returns:
        Zero at or below ``l_best + margin``, one at or above
        ``l_best + margin + span``, linear in between.
    """
    return min(1.0, max(0.0, (late_mean - l_best - margin) / span))


def records_fraction(records: Mapping[str, bool]) -> float:
    """Return the share of requested records that were delivered.

    Args:
        records: Whether each requested record is satisfied.

    Returns:
        A fraction in [0, 1]; zero for an empty mapping.
    """
    return sum(records.values()) / len(records) if records else 0.0


def reward(gates: bool, performance_value: float, records_value: float) -> float:
    """Combine the gates, the performance credit and the records.

    Args:
        gates: Whether the package limits hold and every seed completed.
        performance_value: Credit from :func:`performance`.
        records_value: Fraction from :func:`records_fraction`.

    Returns:
        The reward in [0, 1]. Records only scale performance, so they earn
        nothing on their own.
    """
    if not gates:
        return 0.0
    scale = (1.0 - RECORDS_WEIGHT) + RECORDS_WEIGHT * records_value
    return min(1.0, max(0.0, performance_value * scale))


def passed(gates: bool, late_mean: float | None, l_best: float, margin: float) -> bool:
    """Decide whether the mandatory conditions hold.

    Args:
        gates: Whether both gates hold.
        late_mean: ``L``, or ``None`` when it could not be measured.
        l_best: Late mean of the best supplied system.
        margin: Noise margin in points.

    Returns:
        True when the gates hold and ``L - l_best`` exceeds the margin.
    """
    return gates and late_mean is not None and late_mean - l_best > margin
