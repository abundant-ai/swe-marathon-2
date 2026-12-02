"""The reward, as pure functions of measured accuracies.

For a set of runs, ``A`` is the mean, over the evaluation seeds and over the
late increments, of test accuracy in percent (0 to 100) on the private test
images. ``A_sub`` comes from the submission's runs; ``A_floor`` and ``A_mid``
come from the stored runs of the two anchor systems on the same seeds.

    performance = 0                                              A_sub <= A_floor
                  0.5 * (A_sub - A_floor) / (A_mid - A_floor)    A_floor < A_sub <= A_mid
                  0.5 + 0.5 * (A_sub - A_mid) / (100 - A_mid)    A_mid < A_sub
    reward      = gates * performance * (0.9 + 0.1 * records)
    passed      = gates and A_sub >= A_mid - pass_margin
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

RECORDS_WEIGHT = 0.1
MIDPOINT_CREDIT = 0.5
TOP_ACCURACY = 100.0


@dataclass(frozen=True)
class AccuracyScore:
    """Credit for one late accuracy and whether it reaches the midpoint.

    Attributes:
        performance: Credit in [0, 1].
        reaches_midpoint: Whether ``A_sub >= A_mid - pass_margin``.
    """

    performance: float
    reaches_midpoint: bool


def seed_late_means(
    curves: Mapping[int, Sequence[float]], late_start: int
) -> dict[int, float]:
    """Average each seed's late-increment accuracy, in percent.

    Args:
        curves: Test accuracy in [0, 1] per increment for each seed; every
            seed covers the same increments.
        late_start: Zero-based index of the first late increment.

    Returns:
        Per seed, 100 times the mean accuracy over increments from
        ``late_start`` on.

    Raises:
        ValueError: There are no seeds, seeds differ in length, or no
            increment is late.
    """
    if not curves or len({len(curve) for curve in curves.values()}) != 1:
        raise ValueError("every seed must cover the same increments")
    means: dict[int, float] = {}
    for seed, curve in curves.items():
        late = [100.0 * value for value in curve[late_start:]]
        if not late:
            raise ValueError("no increment is late")
        means[seed] = math.fsum(late) / len(late)
    return means


def late_accuracy(curves: Mapping[int, Sequence[float]], late_start: int) -> float:
    """Compute ``A`` for a set of runs.

    The submission and both anchors go through this one function, so equal
    curves give exactly equal values.

    Args:
        curves: Test accuracy in [0, 1] per increment for each seed.
        late_start: Zero-based index of the first late increment.

    Returns:
        The mean over seeds of :func:`seed_late_means`, in percent. Every
        seed has the same number of late increments, so this is also the
        mean over all seeds and late increments.

    Raises:
        ValueError: As for :func:`seed_late_means`.
    """
    means = seed_late_means(curves, late_start)
    return math.fsum(means[seed] for seed in sorted(means)) / len(means)


def check_anchors(a_floor: float, a_mid: float) -> None:
    """Require anchors the reward can be drawn between.

    Args:
        a_floor: ``A`` of the floor system.
        a_mid: ``A`` of the midpoint system.

    Raises:
        ValueError: Unless ``a_floor < a_mid < 100`` with both finite.
    """
    if not (
        math.isfinite(a_floor)
        and math.isfinite(a_mid)
        and a_floor < a_mid < TOP_ACCURACY
    ):
        raise ValueError(
            f"anchors must satisfy floor < midpoint < 100, got floor {a_floor!r} "
            f"and midpoint {a_mid!r}"
        )


def accuracy_score(
    a_sub: float, a_floor: float, a_mid: float, pass_margin: float
) -> AccuracyScore:
    """Map the submission's late accuracy to credit and to the pass decision.

    The only place either is computed. Credit is piecewise linear: zero at
    or below the floor, one half at the midpoint, one at 100 percent. With a
    pass margin of zero, ``reaches_midpoint`` is true exactly when the credit
    is at least one half.

    Args:
        a_sub: ``A`` of the submission, in percent.
        a_floor: ``A`` of the floor system.
        a_mid: ``A`` of the midpoint system.
        pass_margin: Points below the midpoint that still count as reaching
            it; not negative.

    Returns:
        The credit and the pass decision.

    Raises:
        ValueError: The anchors fail :func:`check_anchors`, or ``a_sub`` is
            not a finite number.
    """
    check_anchors(a_floor, a_mid)
    if not math.isfinite(a_sub):
        raise ValueError(f"late accuracy must be finite, got {a_sub!r}")
    if a_sub <= a_floor:
        credit = 0.0
    elif a_sub < a_mid:
        # Rounding must not lift a value below the midpoint to its credit.
        credit = min(
            MIDPOINT_CREDIT * (a_sub - a_floor) / (a_mid - a_floor),
            math.nextafter(MIDPOINT_CREDIT, 0.0),
        )
    elif a_sub == a_mid:
        credit = MIDPOINT_CREDIT
    else:
        credit = MIDPOINT_CREDIT + (1.0 - MIDPOINT_CREDIT) * (a_sub - a_mid) / (
            TOP_ACCURACY - a_mid
        )
    return AccuracyScore(
        performance=min(1.0, max(0.0, credit)),
        reaches_midpoint=a_sub >= a_mid - pass_margin,
    )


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
        performance_value: Credit from :func:`accuracy_score`.
        records_value: Fraction from :func:`records_fraction`.

    Returns:
        The reward in [0, 1]. Records only scale performance, so they earn
        nothing on their own.
    """
    if not gates:
        return 0.0
    scale = (1.0 - RECORDS_WEIGHT) + RECORDS_WEIGHT * records_value
    return min(1.0, max(0.0, performance_value * scale))
