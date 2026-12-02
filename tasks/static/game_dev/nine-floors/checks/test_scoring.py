"""Boundary checks for the reward rule, the session comparison and the session runner."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests" / "harness")]

from runner import FRAME_SHAPE, run
from verifier.compare import judge
from verifier.contracts import Settings
from verifier.reward import clipped

SETTINGS = Settings()


@pytest.mark.parametrize(
    ("passed", "total", "expected"),
    [
        (0, 383, 0.0),
        (344, 383, 0.0),
        (345, 383, (345 / 383 - 0.9) / 0.1),
        (383, 383, 1.0),
        (9, 10, 0.0),
        (90, 100, 0.0),
        (95, 100, 0.5),
        (100, 100, 1.0),
    ],
)
def test_reward_is_zero_to_the_floor_then_linear(
    passed: int, total: int, expected: float
) -> None:
    """Nothing is paid up to 90 percent, and the rest rises linearly to one."""
    assert clipped(passed, total, SETTINGS.floor) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize(
    ("passed", "total", "floor"),
    [(1, 0, 0.9), (-1, 10, 0.9), (11, 10, 0.9), (5, 10, 1.0)],
)
def test_reward_rejects_impossible_counts(
    passed: int, total: int, floor: float
) -> None:
    """Counts outside the suite and a floor of one are errors, never a score."""
    with pytest.raises(ValueError):
        clipped(passed, total, floor)


def frames(value: int) -> np.ndarray:
    """One frame filled with a constant."""
    return np.full((1, *FRAME_SHAPE), value, np.uint8)


def test_frames_match_within_two_and_fail_at_three() -> None:
    """A channel may differ by two from the original, not by three."""
    want = [{"frame": 0, "typed": True}]
    assert judge(
        want, frames(100), [{"frame": 0, "typed": True}], frames(102), SETTINGS
    )[0]
    assert judge(
        want, frames(100), [{"frame": 0, "typed": True}], frames(98), SETTINGS
    )[0]
    assert not judge(
        want, frames(100), [{"frame": 0, "typed": True}], frames(103), SETTINGS
    )[0]
    one_pixel = frames(100).copy()
    one_pixel[0, 5, 7, 1] = 104
    passed, reason, call = judge(
        want, frames(100), [{"frame": 0, "typed": True}], one_pixel, SETTINGS
    )
    assert not passed and "1 pixels" in reason and call == 0


def test_reward_done_types_and_errors_are_compared() -> None:
    """Rewards allow 0.0001, endings and error kinds must be equal, and types must be exact."""
    want = [{"reward": 1.0, "done": False, "typed": True}]
    blank = frames(0)
    assert judge(
        want,
        blank,
        [{"reward": 1.00009, "done": False, "typed": True}],
        blank,
        SETTINGS,
    )[0]
    assert not judge(
        want, blank, [{"reward": 1.0002, "done": False, "typed": True}], blank, SETTINGS
    )[0]
    assert not judge(
        want, blank, [{"reward": 1.0, "done": True, "typed": True}], blank, SETTINGS
    )[0]
    assert not judge(
        want, blank, [{"reward": 1.0, "done": False, "typed": False}], blank, SETTINGS
    )[0]
    assert not judge(
        want,
        blank,
        [{"reward": float("nan"), "done": False, "typed": True}],
        blank,
        SETTINGS,
    )[0]
    assert not judge(want, blank, [{"error": "error"}], blank, SETTINGS)[0]
    refused = [{"error": "ValueError"}]
    assert judge(refused, blank, [{"error": "ValueError"}], blank, SETTINGS)[0]
    assert not judge(refused, blank, [{"error": "error"}], blank, SETTINGS)[0]
    assert not judge(refused, blank, [{"ok": True}], blank, SETTINGS)[0]
    assert not judge(want, blank, [], blank, SETTINGS)[0]
    assert not judge(want, blank, None, blank, SETTINGS)[0]


class Counter:
    """A tiny game: the frame shows how many turns were played."""

    def __init__(self, level: dict) -> None:
        if level.get("bad"):
            raise ValueError("bad level")
        self.turns = 0

    def step(self, action: int, rolls: list) -> tuple[float, bool]:
        if not 0 <= action <= 42:
            raise ValueError("bad action")
        self.turns += 1
        return 0.5, self.turns >= 3

    def frame(self) -> np.ndarray:
        return np.full(FRAME_SHAPE, self.turns, np.uint8)


def test_runner_reports_results_types_and_errors() -> None:
    """The runner records every call, including refusals, without stopping the session."""
    ops = [
        ["new", 0, 0],
        ["frame", 0],
        ["step", 0, 1, [0.5]],
        ["step", 0, 99, [0.5]],
        ["frame", 0],
        ["scribble", 0],
        ["frame", 0],
        ["untouched", 0],
        ["new", 1, 1],
        ["step", 1, 1, [0.5]],
    ]
    results, pictures = run(Counter, [{}, {"bad": True}], ops)
    assert results[0] == {"ok": True}
    assert results[2] == {"reward": 0.5, "done": False, "typed": True}
    assert results[3] == {"error": "ValueError"}
    assert results[7] == {"same": True}
    assert results[8] == {"error": "ValueError"}
    assert results[9] == {"error": "error"}
    assert [int(p[0, 0, 0]) for p in pictures] == [0, 1, 1]


def test_runner_flags_loose_return_types() -> None:
    """NumPy scalars and wrong frame shapes are reported as untyped."""

    class Loose(Counter):
        def step(self, action: int, rolls: list) -> tuple:
            return np.float32(0.5), np.bool_(False)

        def frame(self) -> np.ndarray:
            return np.zeros((10, 10, 3), np.uint8)

    results, _ = run(Loose, [{}], [["new", 0, 0], ["step", 0, 1, [0.5]], ["frame", 0]])
    assert results[1]["typed"] is False and results[2]["typed"] is False
