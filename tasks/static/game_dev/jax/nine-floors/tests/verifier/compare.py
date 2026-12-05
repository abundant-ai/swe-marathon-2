"""Compare what a delivered game returned with what the original returned."""

from typing import Any

import numpy as np

from .contracts import Settings


def judge(
    expected: list[dict],
    expected_frames: np.ndarray,
    results: Any,
    frames: np.ndarray,
    settings: Settings,
) -> tuple[bool, str, int]:
    """Decide whether one session matched, call by call.

    Args:
        expected: The original's result for each call.
        expected_frames: The original's frames for the session.
        results: The delivered game's result for each call.
        frames: The delivered game's frames for the session.
        settings: Tolerances.

    Returns:
        Whether every call matched, the first mismatch described, and its call index.
    """
    if not isinstance(results, list) or len(results) != len(expected):
        return False, "the session did not return one result per call", 0
    for index, (want, got) in enumerate(zip(expected, results, strict=True)):
        if not isinstance(got, dict):
            return False, "malformed result", index
        if "error" in want or "error" in got:
            if want.get("error") != got.get("error"):
                return (
                    False,
                    f"expected {want.get('error', 'a result')}, got {got.get('error', 'a result')}",
                    index,
                )
            continue
        if got.get("typed") is False:
            return False, "wrong return type", index
        if "reward" in want:
            reward, done = got.get("reward"), got.get("done")
            if not isinstance(reward, (int, float)) or not np.isfinite(reward):
                return False, "reward is not a finite number", index
            if abs(float(reward) - want["reward"]) > settings.reward_tolerance:
                return (
                    False,
                    f"reward {float(reward):.5f}, expected {want['reward']:.5f}",
                    index,
                )
            if done is not want["done"]:
                return False, f"done {done}, expected {want['done']}", index
        if "frame" in want:
            at = got.get("frame")
            if (
                not isinstance(at, int)
                or isinstance(at, bool)
                or not 0 <= at < len(frames)
            ):
                return False, "missing frame", index
            gap = np.abs(
                frames[at].astype(np.int16)
                - expected_frames[want["frame"]].astype(np.int16)
            )
            worst = int(gap.max())
            if worst > settings.channel_tolerance:
                pixels = int((gap.max(axis=-1) > settings.channel_tolerance).sum())
                return (
                    False,
                    f"frame differs in {pixels} pixels (largest difference {worst})",
                    index,
                )
        if "same" in want and got.get("same") is not want["same"]:
            return False, "the level passed in was modified", index
        if "ok" in want and got.get("ok") is not True:
            return False, "call failed", index
    return True, "", -1
