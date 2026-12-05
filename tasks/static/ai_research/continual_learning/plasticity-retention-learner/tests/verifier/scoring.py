"""Turns measurements into the published reward. Pure functions only."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def stream_score(
    current: Sequence[float],
    earlier: Sequence[float],
    failed: bool,
) -> dict[str, float | None]:
    """Score one stream from its measurements.

    Args:
        current: Held-out accuracy on each measured task while it is taught.
            A task that was not measured must be supplied as 0.
        earlier: Mean accuracy on earlier tasks at each retention read. A
            read that was not taken must be supplied as 0. Empty for a
            stream whose tasks contradict each other, which has no
            retention term.
        failed: The learner broke the stream's contract.

    Returns:
        "raw_plasticity" (mean held-out accuracy on tasks while taught),
        "raw_retention" (mean accuracy on earlier tasks, or None without a
        retention term) and "score": their geometric mean, or raw_plasticity
        alone without a retention term, and 0 for a failed stream. The score
        is an accuracy in [0, 1] and is not rescaled against any other
        learner. "raw_score" repeats it under its earlier name.
    """
    raw_plasticity = sum(current) / len(current)
    raw_retention: float | None = None
    score = raw_plasticity
    if earlier:
        raw_retention = sum(earlier) / len(earlier)
        score = math.sqrt(raw_plasticity * raw_retention)
    if failed:
        score = 0.0
    return {
        "score": score,
        "raw_plasticity": raw_plasticity,
        "raw_retention": raw_retention,
        "raw_score": score,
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
        gate_passed: K. Whether the learner follows the interface contract
            and keeps no examples.
        accuracy: A, from panel_score.
        record_share: D. Fraction of the development record that is present.

    Returns:
        The reward in [0, 1].
    """
    if not gate_passed:
        return 0.0
    return accuracy * (0.9 + 0.1 * record_share)
