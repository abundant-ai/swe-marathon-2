"""The reward rule of the harness optimization tasks: K x Q x (0.9 + 0.1 x R).

K is the interface gate, Q is the measured quality, and R is the share of the
development record that was kept. Each task measures the three parts its own
way; this module holds what they have in common: the weight, the record's
fixed location, and the formula.

This module is kept in one place and copied to where it is used. Change the
original, not a copy.
"""

from __future__ import annotations

# Most of the score that a missing development record can cost.
RECORD_WEIGHT = 0.1
# The development record's folder, directly under the delivered package.
RECORD_FOLDER = "dev"
# The progress file's exact name inside that folder.
PROGRESS_FILE = "PROGRESS.MD"


def final_reward(quality: float, interface_passed: bool, record_share: float) -> float:
    """Combine the three parts of the reward.

    Args:
        quality: Q, the task's quality measure on a 0 to 1 scale.
        interface_passed: K, whether the delivered work follows the public
            contract.
        record_share: R, how much of the development record is present, from
            0 to 1.

    Returns:
        0 when the contract is not followed. Otherwise the quality, lowered by
        at most RECORD_WEIGHT of itself for a missing record. A complete record
        returns the quality unchanged, and no record can earn anything alone.

    Raises:
        ValueError: A part is outside its range.
    """
    if not 0 <= quality <= 1 or not 0 <= record_share <= 1:
        raise ValueError("Reward part out of range")
    if not interface_passed:
        return 0.0
    return quality * (1 - RECORD_WEIGHT * (1 - record_share))
