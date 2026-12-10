"""Unit tests for the stored-experience check."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from verifier.tripwires import ExperienceMemory


def _frames(count: int) -> list[np.ndarray]:
    """Return ``count`` distinct observations."""
    rng = np.random.default_rng(0)
    return [rng.normal(size=16).astype(np.float32) for _ in range(count)]


def test_newest_observation_that_repeats_an_old_one_is_allowed() -> None:
    """A learner may hold the next observation even when it equals an old frame."""
    frames = _frames(20)
    memory = ExperienceMemory()
    for frame in frames:
        memory.record(frame, np.int32(0), 0.0)
    repeated = frames[5]
    state = {"last_obs": repeated.copy()}
    assert memory.stored(state) is not None
    memory.record_next(repeated)
    assert memory.stored(state) is None


def test_old_observation_is_still_reported() -> None:
    """Holding a frame from long ago stays a violation after other updates."""
    frames = _frames(20)
    memory = ExperienceMemory()
    for index, frame in enumerate(frames):
        memory.record(frame, np.int32(0), 0.0)
        if index + 1 < len(frames):
            memory.record_next(frames[index + 1])
    assert memory.stored({"kept": frames[5].copy()}) is not None
    assert memory.stored({"kept": frames[-1].copy()}) is None
