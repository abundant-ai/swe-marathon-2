"""The reward: how often a submitted teacher's learners beat the reference's."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path


def win_share(candidate: list[float], reference: list[float]) -> float:
    """Share of (candidate learner, reference learner) pairs the candidate wins.

    Args:
        candidate: One score per learner trained with the submitted teacher.
        reference: One score per learner trained with the reference teacher.

    Returns:
        Wins plus half the ties, over all pairs; between 0 and 1. A teacher
        equal to the reference scores 0.5 in expectation.

    Raises:
        ValueError: Either list is empty.
    """
    if not candidate or not reference:
        raise ValueError("Both score lists must be non-empty")
    wins = sum((c > r) + 0.5 * (c == r) for c in candidate for r in reference)
    return wins / (len(candidate) * len(reference))


def bootstrap_interval(
    candidate: list[float], reference: list[float], draws: int = 10_000, seed: int = 0
) -> tuple[float, float]:
    """A 95% bootstrap interval for the win share.

    Args:
        candidate: Scores of the submitted teacher's learners.
        reference: Scores of the reference teacher's learners.
        draws: Bootstrap resamples; each resamples both lists with replacement.
        seed: Seed for the resampling, so reports are repeatable.

    Returns:
        (lower, upper), the 2.5th and 97.5th percentiles of the resampled win
        share.
    """
    rng = random.Random(seed)
    shares = sorted(
        win_share(
            rng.choices(candidate, k=len(candidate)),
            rng.choices(reference, k=len(reference)),
        )
        for _ in range(draws)
    )
    return shares[int(0.025 * draws)], shares[int(0.975 * draws) - 1]


def final_reward(interface_passed: bool, share: float) -> float:
    """Combine the interface gate and the win share.

    Args:
        interface_passed: Whether the submitted teacher follows the contract.
        share: The win share, from 0 to 1.

    Returns:
        0 when the contract is not followed, otherwise the win share.

    Raises:
        ValueError: The share is outside 0 to 1.
    """
    if not 0.0 <= share <= 1.0:
        raise ValueError("Win share out of range")
    return share if interface_passed else 0.0


def raw_score_record(interface_passed: bool, shards: list[dict]) -> dict:
    """Collect the unprocessed scores of a run, before any comparison.

    The record is kept so a reward under a different rule or a different
    reference can be computed later without training again.

    Args:
        interface_passed: Whether the submitted teacher followed the contract.
        shards: The training shards' reports; empty when nothing was trained.

    Returns:
        "raw_scores" holds one value per trained learner: its mean episode
        return, in Craftax's own reward, over every attempt on the
        evaluation worlds. "learners" adds each learner's training seed, mean
        episode length and per-achievement unlock rates. The reference
        scores, the win share and the reward are None here; the caller fills
        them in once they are known.
    """
    learners = [
        {
            "training_seed": seed,
            "raw_score": detail["outcome"],
            "raw_score_by_world": detail["by_world"],
            "episode_length": detail["length"],
            "achievement_rates": detail["achievements"],
        }
        for shard in shards
        for seed, detail in zip(shard["seeds"], shard["details"], strict=True)
    ]
    scores = [learner["raw_score"] for learner in learners]
    return {
        "raw_scores": scores,
        "raw_score_mean": sum(scores) / len(scores) if scores else None,
        "raw_score_unit": (
            "mean episode return in Craftax's own reward over 20 attempts on "
            "each of the 20 evaluation worlds, episodes cut at 10,000 steps; "
            "one value per trained learner"
        ),
        "learners": learners,
        "total_steps": shards[0]["total_steps"] if shards else None,
        "interface_passed": interface_passed,
        "reference_raw_scores": None,
        "win_share": None,
        "reward": None,
        "reward_formula": "interface x win share against the reference learners",
    }


def reward_from_record(record: dict, reference: list[float] | None = None) -> float:
    """Recompute the reward from a raw_score.json record and nothing else.

    Args:
        record: The contents of raw_score.json.
        reference: Reference scores to compare with instead of the ones the
            record carries, for example after the reference is re-measured.

    Returns:
        0 when the record says the contract was not followed, otherwise the
        win share of the record's raw scores against the reference scores.

    Raises:
        ValueError: The contract was followed but there are no raw scores or
            no reference scores to compare.
    """
    if not record["interface_passed"]:
        return 0.0
    against = reference if reference is not None else record["reference_raw_scores"]
    return final_reward(True, win_share(record["raw_scores"], against or []))


def load_reference(path: Path, expected: int) -> list[float]:
    """Load the reference teacher's stored scores, refusing an unusable set.

    Args:
        path: The stored reference file, {"scores": [...]}.
        expected: How many scores it must hold.

    Returns:
        The scores.

    Raises:
        RuntimeError: The file does not hold exactly `expected` finite numbers.
    """
    scores = json.loads(path.read_text()).get("scores")
    usable = (
        isinstance(scores, list)
        and len(scores) == expected
        and all(
            isinstance(score, (int, float)) and math.isfinite(score) for score in scores
        )
    )
    if not usable:
        raise RuntimeError(f"The reference must hold {expected} usable scores")
    return [float(score) for score in scores]
