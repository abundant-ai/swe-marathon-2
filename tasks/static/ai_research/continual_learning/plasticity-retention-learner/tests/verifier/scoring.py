"""Turns measurements into the published reward. Pure functions only."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Reference:
    """Method-independent anchors for one stream.

    Attributes:
        plasticity_floor: Plain Adam's mean accuracy on the incoming examples
            of the measured tasks.
        plasticity_ceiling: The same mean for a network that is initialised
            afresh at the start of every task.
        retention_floor: Plain Adam's mean accuracy on earlier tasks over the
            retention reads, or None for a stream whose tasks contradict.
        retention_ceiling: The same mean for networks trained jointly on the
            tasks seen at each read, or None.
    """

    plasticity_floor: float
    plasticity_ceiling: float
    retention_floor: float | None
    retention_ceiling: float | None


def normalised(value: float, floor: float, ceiling: float) -> float:
    """Place a value between a floor and a ceiling on a 0 to 1 scale.

    Args:
        value: The learner's measurement.
        floor: Measurement that earns 0.
        ceiling: Measurement that earns 1. Must exceed the floor.

    Returns:
        (value - floor) / (ceiling - floor), clipped to [0, 1].

    Raises:
        ValueError: The ceiling does not exceed the floor.
    """
    if ceiling <= floor:
        raise ValueError("A reference ceiling must exceed its floor")
    return min(1.0, max(0.0, (value - floor) / (ceiling - floor)))


def stream_score(
    current: Sequence[float],
    earlier: Sequence[float],
    reference: Reference,
    failed: bool,
) -> dict[str, float | None]:
    """Score one stream from its measurements.

    Args:
        current: Accuracy on each measured task's examples as they arrive.
            A task that was not measured must be supplied as 0.
        earlier: Mean accuracy on earlier tasks at each retention read. A
            read that was not taken must be supplied as 0.
        reference: The stream's anchors.
        failed: The learner broke the stream's contract.

    Returns:
        "raw_plasticity" (mean accuracy on incoming examples),
        "raw_retention" (mean accuracy on earlier tasks, or None when the
        stream has no retention term) and "raw_score": their geometric mean,
        or raw_plasticity alone without a retention term, and 0 for a failed
        stream. "score" equals raw_score: no anchor enters the reward.
        "raw_floor" and "raw_ceiling" are the same combination of the floors
        and of the ceilings, reported for comparison. "plasticity" and
        "retention" place each measurement between its own anchors and are
        reported for diagnosis only; retention is 1 without a retention term.
    """
    raw_plasticity = sum(current) / len(current)
    plasticity = normalised(
        raw_plasticity, reference.plasticity_floor, reference.plasticity_ceiling
    )
    raw_retention: float | None
    if reference.retention_ceiling is None or reference.retention_floor is None:
        raw_retention = None
        retention = 1.0
        raw_score = raw_plasticity
        floor = reference.plasticity_floor
        ceiling = reference.plasticity_ceiling
    else:
        raw_retention = sum(earlier) / len(earlier)
        retention = normalised(
            raw_retention, reference.retention_floor, reference.retention_ceiling
        )
        raw_score = math.sqrt(raw_plasticity * raw_retention)
        floor = math.sqrt(reference.plasticity_floor * reference.retention_floor)
        ceiling = math.sqrt(reference.plasticity_ceiling * reference.retention_ceiling)
    return {
        "plasticity": plasticity,
        "retention": retention,
        "score": 0.0 if failed else raw_score,
        "raw_plasticity": raw_plasticity,
        "raw_retention": raw_retention,
        "raw_score": 0.0 if failed else raw_score,
        "raw_floor": floor,
        "raw_ceiling": ceiling,
    }


def panel_score(scores: Mapping[str, float], kinds: Mapping[str, str]) -> float:
    """Combine stream scores into A, the accuracy term of the reward.

    Args:
        scores: Score of every stream in the panel, by stream name.
        kinds: Kind of every stream in the panel, by stream name. Its keys
            fix the denominator; a stream missing from scores counts as 0.

    Returns:
        The geometric mean over kinds of the arithmetic mean of the stream
        scores within each kind.
    """
    by_kind: dict[str, list[float]] = {}
    for name, kind in kinds.items():
        by_kind.setdefault(kind, []).append(scores.get(name, 0.0))
    means = [sum(values) / len(values) for values in by_kind.values()]
    if not means or min(means) <= 0.0:
        return 0.0
    return math.exp(sum(math.log(mean) for mean in means) / len(means))


def final_reward(gate_passed: bool, accuracy: float, record_share: float) -> float:
    """Compute the published reward, K x A x (0.9 + 0.1 x D).

    Args:
        gate_passed: K. Whether the learner follows the interface contract.
        accuracy: A, from panel_score.
        record_share: D. Fraction of the development record that is present.

    Returns:
        The reward in [0, 1].
    """
    if not gate_passed:
        return 0.0
    return accuracy * (0.9 + 0.1 * record_share)
