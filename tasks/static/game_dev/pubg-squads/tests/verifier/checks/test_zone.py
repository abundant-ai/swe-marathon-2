"""Numerical checks on verifier-measured zone movement, timings and exposure."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True)
class Circle:
    """A boundary in map-plane metres, measured in one independently captured game view."""

    x: float
    y: float
    radius: float


@dataclass(frozen=True)
class ZoneFrame:
    """One pair of simultaneous client observations relative to first player control."""

    seconds: float
    a: Circle
    b: Circle
    destination: Circle


RADII = (400.0, 300.0, 205.0, 120.0, 50.0, 0.0)
DAMAGE = (1, 2, 4, 8, 12)
PHASES = (
    (0, 60, 90),
    (90, 140, 165),
    (165, 205, 225),
    (225, 255, 270),
    (270, 290, 300),
)
CLOSURE = PHASES[-1][2]
SAMPLE_TIMES = tuple(
    when
    for start, move, end in PHASES
    for when in (
        start,
        (start + move) / 2,
        move,
        *(move + (end - move) * f for f in (0.25, 0.5, 0.75)),
    )
)


def phase_index(seconds: float) -> int:
    """Select the phase shown on the HUD at the given round time.

    Args:
        seconds: Elapsed seconds since players gained control.

    Returns:
        Zero-based phase, including the final phase after closure.
    """
    return next(
        (i for i, (_, _, end) in enumerate(PHASES) if seconds < end), len(PHASES) - 1
    )


def expected_radius(seconds: float) -> float:
    """Compute the public circle radius at an elapsed round time.

    Args:
        seconds: Seconds since play began, excluding the lobby countdown.

    Returns:
        Radius in metres, including zero at and after final closure.

    Raises:
        ValueError: A timestamp is negative or non-finite.
    """
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Invalid match time")
    if seconds >= CLOSURE:
        return 0.0
    phase = phase_index(seconds)
    _, move, end = PHASES[phase]
    fraction = max(0.0, seconds - move) / (end - move)
    return RADII[phase] + fraction * (RADII[phase + 1] - RADII[phase])


def circle_close(actual: Circle, expected: Circle, tolerance: float) -> bool:
    """Compare centres and radii in a common independently calibrated map frame.

    Args:
        actual: Observed circle in metres.
        expected: Reference circle at the same moment.
        tolerance: Maximum positional and radial measurement uncertainty in metres.

    Returns:
        True when both nonnegative finite circles agree within the tolerance.
    """
    values = (
        actual.x,
        actual.y,
        actual.radius,
        expected.x,
        expected.y,
        expected.radius,
    )
    return (
        all(math.isfinite(value) for value in values)
        and actual.radius >= 0
        and expected.radius >= 0
        and math.hypot(actual.x - expected.x, actual.y - expected.y) <= tolerance
        and abs(actual.radius - expected.radius) <= tolerance
    )


def check_schedule(frames: tuple[ZoneFrame, ...], tolerance_m: float = 3.0) -> bool:
    """Check the hold, all contractions and final closure across two client views.

    Args:
        frames: Ordered independent observations, running without a winner through closure.
            Every phase needs samples near start, mid-hold, shrink start, each quarter of
            motion and arrival. The final point must be sampled at or after final closure.
        tolerance_m: Maximum world-space measurement uncertainty, including frame timing.

    Returns:
        True only if all phase windows are covered and both measured radii follow the schedule.
    """
    if not frames or not math.isfinite(tolerance_m) or tolerance_m < 0:
        return False
    times = [frame.seconds for frame in frames]
    if any(not math.isfinite(t) or t < 0 for t in times) or any(
        a >= b for a, b in pairwise(times)
    ):
        return False
    if times[-1] < CLOSURE or any(
        min(abs(t - target) for t in times) > 1.0 for target in SAMPLE_TIMES
    ):
        return False
    for frame in frames:
        radius = expected_radius(frame.seconds)
        if not circle_close(frame.a, frame.b, tolerance_m):
            return False
        if any(
            abs(circle.radius - radius) > tolerance_m for circle in (frame.a, frame.b)
        ):
            return False
    return True


def check_motion(frames: tuple[ZoneFrame, ...], tolerance_m: float = 3.0) -> bool:
    """Check whether the advertised next circle predicts the observed movement.

    Args:
        frames: Paired, time-indexed circle samples used for the schedule check.
        tolerance_m: Independent measurement tolerance in world metres.

    Returns:
        True when holds are stationary, destination circles stay nested and fixed
        per phase, and observed centres and radii follow the interpolated path.
    """
    if not check_schedule(frames, tolerance_m):
        return False
    for phase, (start, move, end) in enumerate(PHASES):
        samples = [frame for frame in frames if start <= frame.seconds < end]
        if not samples or samples[0].seconds > start + 1:
            return False
        initial, target = samples[0].a, samples[0].destination
        shift = math.hypot(initial.x - target.x, initial.y - target.y)
        if (
            abs(target.radius - RADII[phase + 1]) > tolerance_m
            or shift + target.radius > initial.radius + tolerance_m
        ):
            return False
        for frame in samples:
            alpha = max(0.0, frame.seconds - move) / (end - move)
            expected = Circle(
                initial.x + alpha * (target.x - initial.x),
                initial.y + alpha * (target.y - initial.y),
                expected_radius(frame.seconds),
            )
            if not circle_close(frame.destination, target, tolerance_m):
                return False
            if not all(
                circle_close(circle, expected, tolerance_m)
                for circle in (frame.a, frame.b)
            ):
                return False
        arrival = next(frame for frame in frames if frame.seconds >= end)
        if not all(
            circle_close(circle, target, tolerance_m)
            for circle in (arrival.a, arrival.b)
        ):
            return False
    return True
