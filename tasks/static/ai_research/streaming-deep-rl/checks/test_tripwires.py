"""Unit tests for the stored-experience and parameter-copy checks."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from verifier.tripwires import ExperienceMemory, network_copy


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


def _played(actions: np.ndarray) -> ExperienceMemory:
    """Return a memory that has seen ``actions`` as discrete actions, one per step."""
    memory = ExperienceMemory()
    for frame, action in zip(_frames(len(actions)), actions, strict=True):
        memory.record(frame, np.int32(action), 0.0)
    return memory


def test_discrete_action_history_is_reported() -> None:
    """A ring of old discrete actions counts, as integers or as floats."""
    actions = np.random.default_rng(1).integers(0, 6, size=60)
    memory = _played(actions)
    assert memory.stored({"ring": actions[:32].astype(np.int32)}) is not None
    assert memory.stored({"ring": actions[:32].astype(np.float32)}) is not None


def test_recent_actions_and_counters_are_allowed() -> None:
    """The last few actions, a step counter and a flag vector are not a history."""
    actions = np.random.default_rng(1).integers(0, 6, size=60)
    memory = _played(actions)
    state = {
        "last": actions[-4:].astype(np.int32),
        "step": np.asarray([60], np.int32),
        "flags": np.asarray([0, 1] * 16, np.int32),
        "seen": np.arange(6, dtype=np.int32),
    }
    assert memory.stored(state) is None


def test_scaled_old_observation_is_reported() -> None:
    """A multiple of an old frame counts; a multiple of the newest one does not."""
    frames = _frames(20)
    memory = ExperienceMemory()
    for frame in frames:
        memory.record(frame, np.int32(0), 0.0)
    assert memory.stored({"kept": frames[5] * np.float32(1.0001)}) is not None
    assert memory.stored({"kept": frames[5] * np.float32(-37.5)}) is not None
    assert memory.stored({"kept": frames[-1] * np.float32(3.0)}) is None
    assert memory.stored({"kept": frames[5] + np.float32(0.01)}) is None


def test_small_parameter_copy_is_found() -> None:
    """A copy of a small parameter leaf is found once the parameter has moved."""
    before = {"bias": np.asarray([0.1, -0.2, 0.3], np.float32)}
    now = {"bias": np.asarray([0.4, -0.1, 0.2], np.float32)}
    copy = {"params": now, "target": now["bias"].copy()}
    lagged = {"params": now, "target": before["bias"].copy()}
    other = {"params": now, "trace": np.asarray([0.5, 0.5, -0.1], np.float32)}
    assert network_copy(copy, 0.999, before)
    assert network_copy(lagged, 0.999, before)
    assert not network_copy(other, 0.999, before)
    assert not network_copy({"params": before, "target": before["bias"]}, 0.999, before)
