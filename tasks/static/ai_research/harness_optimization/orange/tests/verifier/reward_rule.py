"""The reward rule of the harness optimization tasks: K x Q.

K is the interface gate and Q is the measured quality. Each task measures both
parts its own way; this module holds the shared formula and bounds check.

This module is kept in one place and copied to where it is used. Change the
original, not a copy.
"""

from __future__ import annotations


def final_reward(quality: float, interface_passed: bool) -> float:
    """Combine the interface gate and measured quality into the final reward.

    Args:
        quality: Q, the task's quality measure on a 0 to 1 scale.
        interface_passed: K, whether the delivered work follows the public
            contract.

    Returns:
        0.0 when the contract is not followed, otherwise quality unchanged.

    Raises:
        ValueError: quality is outside the inclusive range 0 to 1.
    """
    if not 0 <= quality <= 1:
        raise ValueError("Reward part out of range")
    if not interface_passed:
        return 0.0
    return quality
