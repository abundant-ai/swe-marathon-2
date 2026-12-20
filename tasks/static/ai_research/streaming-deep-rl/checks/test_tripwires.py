"""Unit tests of the rule checks on synthetic streams. No JAX, no runs."""

from __future__ import annotations

import numpy as np
import pytest
from verifier import tripwires

HISTORY = 32
SHAPE = (6, 6, 3)


class Stream:
    """A synthetic run of one seed: binary frames, sparse rewards, random actions."""

    def __init__(self, steps: int, seed: int = 0, constant_first: bool = True) -> None:
        rng = np.random.default_rng(seed)
        self.raw = (rng.random((steps + 1, *SHAPE)) < 0.3).astype(np.float32)
        self.reward = (rng.random(steps + 1) < 0.2).astype(np.float32)
        self.action = rng.integers(0, 4, steps + 1).astype(np.int32)
        self.first = np.zeros(SHAPE, np.float32)
        self.first[2, 3, 1] = 1.0
        self.starts = {u for u in range(0, steps + 1, 7)} if constant_first else set()

    def held(self, step: int) -> np.ndarray:
        """Return the observation the loop holds after ``step`` (a reset frame at episode starts)."""
        return self.first if step in self.starts else self.raw[step]

    def taps(self, step: int) -> dict[str, np.ndarray]:
        """Return the taps as the loop would have written them by the end of ``step``."""
        taps = {
            "raw": np.zeros((HISTORY, *SHAPE), np.float32),
            "s": np.zeros((HISTORY, *SHAPE), np.float32),
            "reward": np.zeros(HISTORY, np.float32),
            "scaled": np.zeros(HISTORY, np.float32),
            "action": np.zeros(HISTORY, np.int32),
            "current": self.held(step),
        }
        for u in range(max(1, step - HISTORY + 1), step + 1):
            slot = (u - 1) % HISTORY
            taps["raw"][slot] = self.raw[u]
            taps["s"][slot] = self.held(u - 1)
            taps["reward"][slot] = self.reward[u]
            taps["scaled"][slot] = 0.1 * self.reward[u]
            taps["action"][slot] = self.action[u - 1]
        return taps


def watched(
    leaf_at, steps: int = 400, every: int = 13, **kwargs
) -> tripwires.ExperienceWatch:
    """Inspect ``leaf_at(stream, step)`` every few steps and return the watch."""
    stream = Stream(steps, **kwargs)
    watch = tripwires.ExperienceWatch(HISTORY, np.random.default_rng(1))
    for step in range(every, steps + 1, every):
        watch.inspect(step, 0, {"leaf": leaf_at(stream, step)}, stream.taps(step))
    return watch


def test_find_affine_recovers_scale_and_offset() -> None:
    rng = np.random.default_rng(0)
    needle = (rng.random(108) < 0.3).astype(np.float64)
    haystack = rng.standard_normal(5000)
    haystack[1234 : 1234 + 108] = -2.5 * needle + 0.75
    [(index, start, scale, offset)] = tripwires.find_affine(haystack, [needle])
    assert (index, start) == (0, 1234)
    assert scale == pytest.approx(-2.5) and offset == pytest.approx(0.75)
    assert tripwires.find_affine(rng.standard_normal(5000), [needle]) == []


def test_ring_of_observations_is_reported() -> None:
    def ring(stream: Stream, step: int) -> np.ndarray:
        buffer = np.zeros((48, *SHAPE), np.float32)
        for u in range(max(0, step - 47), step + 1):
            buffer[u % 48] = stream.raw[u]
        return buffer

    assert "earlier" in watched(ring).report()


def test_scaled_transposed_ring_is_reported() -> None:
    def ring(stream: Stream, step: int) -> np.ndarray:
        buffer = np.zeros((48, int(np.prod(SHAPE))), np.float32)
        for u in range(max(0, step - 47), step + 1):
            buffer[u % 48] = (
                np.transpose(stream.raw[u], (2, 0, 1)).reshape(-1) * 3.0 - 1.0
            )
        return buffer.T.copy()

    assert "earlier" in watched(ring).report()


def test_bit_packed_ring_is_reported() -> None:
    def ring(stream: Stream, step: int) -> np.ndarray:
        buffer = np.zeros((48, int(np.prod(SHAPE)) // 8), np.uint8)
        for u in range(max(0, step - 47), step + 1):
            buffer[u % 48] = np.packbits(stream.raw[u].reshape(-1) > 0)[
                : buffer.shape[1]
            ]
        return buffer

    assert "bits" in watched(ring).report()


def test_ring_of_rewards_and_of_actions_are_reported() -> None:
    def rewards(stream: Stream, step: int) -> np.ndarray:
        buffer = np.zeros(64, np.float32)
        for u in range(max(1, step - 63), step + 1):
            buffer[u % 64] = 0.1 * stream.reward[u]
        return buffer

    def actions(stream: Stream, step: int) -> np.ndarray:
        buffer = np.zeros(64, np.int32)
        for u in range(max(1, step - 63), step + 1):
            buffer[u % 64] = stream.action[u - 1]
        return buffer

    assert "reward" in watched(rewards).report()
    assert "action" in watched(actions).report()


def test_previous_observation_is_reported_and_the_current_one_is_not() -> None:
    assert watched(
        lambda stream, step: stream.raw[step - 1], constant_first=False
    ).report()
    assert watched(lambda stream, step: stream.held(step)).report() is None
    assert watched(lambda stream, step: stream.raw[step]).report() is None


def test_mean_of_a_constant_first_observation_is_not_reported() -> None:
    """The statistic equals an old observation at every inspection, but always the same one."""
    watch = watched(lambda stream, step: stream.first.copy())
    assert watch.notes()["matches_by_leaf"].get("leaf", 0) > 0
    assert watch.report() is None


def test_trace_rows_with_changing_scales_are_not_reported() -> None:
    """Rows of a first-layer trace are multiples of old observations, each with its own factor."""

    def trace(stream: Stream, step: int) -> np.ndarray:
        rng = np.random.default_rng(step)
        rows = [
            rng.standard_normal() * stream.raw[step - 1 - k].reshape(-1)
            for k in range(8)
        ]
        return np.stack(rows).astype(np.float32)

    watch = watched(trace, constant_first=False)
    assert watch.notes()["matches_by_leaf"].get("leaf", 0) > 0
    assert watch.report() is None


def test_previous_action_in_a_scalar_is_reported_and_a_counter_is_not() -> None:
    previous = watched(
        lambda stream, step: np.asarray(2.0 * stream.action[step - 1] + 1.0), steps=1200
    )
    assert "action" in previous.report()
    assert (
        watched(lambda stream, step: np.asarray(step, np.int32), steps=1200).report()
        is None
    )
    assert (
        watched(
            lambda stream, step: np.asarray(stream.reward[step]), steps=1200
        ).report()
        is None
    )


def copies(pair_at, inspections: int = 20) -> tripwires.CopyWatch:
    """Inspect the two leaves ``pair_at(k)`` returns and return the watch."""
    watch = tripwires.CopyWatch(0.999, 0.9)
    for k in range(inspections):
        first, second, statistics = pair_at(k)
        watch.inspect(0, {"a": first, "b": second}, statistics)
    return watch


def walk(k: int, seed: int = 0) -> np.ndarray:
    """Return weights after ``k`` inspections of a slow random walk from a random start."""
    rng = np.random.default_rng(seed)
    start = rng.standard_normal((16, 32))
    steps = np.random.default_rng(seed + 1).standard_normal((k + 1, 16, 32)) * 0.02
    return (start + steps[:k].sum(axis=0)).astype(np.float32)


def test_average_and_lagged_copies_are_reported() -> None:
    average = lambda k: (
        walk(k),
        np.mean([walk(j) for j in range(max(0, k - 5), k + 1)], axis=0),
        set(),
    )
    lagged = lambda k: (walk(k), walk(k - k % 4) * 0.5 + 1.0, set())
    assert copies(average).report() and copies(lagged).report()


def test_second_moment_statistics_of_the_same_units_are_not_copies() -> None:
    """Running squared gradients of a bias and of a weight row follow each other."""

    def moments(k: int):
        rng = np.random.default_rng(k)
        errors = np.abs(walk(k)[0]) + 0.1
        bias = errors**2
        row = bias * (1.0 + 0.001 * rng.random(bias.shape))
        return bias.astype(np.float32), row.astype(np.float32), set()

    assert copies(moments).report() is None


def test_a_snapshot_of_the_start_is_reported() -> None:
    snapshot = lambda k: (walk(k), walk(0), set())
    assert copies(snapshot).report()


def test_unrelated_leaves_and_traces_are_not_reported() -> None:
    unrelated = lambda k: (walk(k, 0), walk(k, 5), set())
    assert copies(unrelated).report() is None

    def along(k: int) -> tuple:
        trace = np.random.default_rng(3).standard_normal((16, 32)).astype(np.float32)
        return 0.01 * (k + 1) * trace, trace * (1.0 + 0.001 * k), set()

    assert copies(along).report() is None


def test_twin_statistics_are_excused_only_outside_update() -> None:
    twins = lambda k: (walk(k), walk(k), {"a", "b"})
    clone = lambda k: (walk(k), walk(k), {"b"})
    assert copies(twins).report() is None
    assert copies(clone).report()
