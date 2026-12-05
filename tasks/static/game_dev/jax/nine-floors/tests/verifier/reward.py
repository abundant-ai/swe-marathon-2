"""The published reward: nothing below the floor, then linear to one."""


def clipped(passed: int, total: int, floor: float) -> float:
    """Turn a count of matched sessions into the reward.

    Args:
        passed: Sessions that matched the original.
        total: Sessions in the suite, a fixed denominator.
        floor: Share of sessions at or below which the reward is zero.

    Returns:
        Zero up to the floor, rising linearly to one when every session matches.

    Raises:
        ValueError: The counts or the floor are out of range.
    """
    if total <= 0 or not 0 <= passed <= total or not 0 <= floor < 1:
        raise ValueError("invalid reward inputs")
    share = passed / total
    if share <= floor:
        return 0.0
    return min(1.0, (share - floor) / (1.0 - floor))
