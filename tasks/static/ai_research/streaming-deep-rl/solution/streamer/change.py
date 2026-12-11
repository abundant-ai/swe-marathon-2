"""Change detection: notice that the interface was replaced, and forget what was tied to it.

Part way through a run the order and scale of the observations, the scale of
the rewards and the labels of the actions may all be drawn again, with no
signal.  A network trained through the old interface does worse than an
untrained one afterwards: its first layer reads the wrong inputs, its inputs
arrive at the wrong scale until the running statistics catch up, and it then
relearns far more slowly than a fresh network learns (the report gives the
measurement).  So the learner watches for the change and, when it sees one, starts
its statistics, traces and networks again.

A false alarm late in a run throws away everything learned, so the detectors
have to tell a replaced interface from the drift of the observations as the
behaviour improves.  Each compares a recent running statistic with a long-run
one, and none keeps an observation or a reward:

* vector observations, their shape: the logarithm of each dimension's
  magnitude relative to the whole observation, centred over the dimensions.
  A common scale cancels exactly, so this profile says which kind of quantity
  sits in which slot; reordering the dimensions moves it whatever happens to
  the scale, and learning to move faster hardly does;
* vector observations, their level: the logarithm of the mean magnitude,
  which a change of scale shifts at once;
* image observations: the largest pixel magnitude of a frame, which is the
  observation scale itself because pixels are zero or one before scaling.

The thresholds were set from traces of full-length runs with and without a
change and are the same on every task.
"""

from __future__ import annotations

import jax.numpy as jnp

from . import config as C
from . import normalize


def statistics(width: int) -> dict:
    """The learner's initial running statistics, the detectors' entries among them.

    Args:
        width: Size of the last axis of an observation.

    Returns:
        The statistics :mod:`normalize` keeps, and next to them the recent
        statistics the detectors compare with those.
    """
    return {
        **normalize.stats_init(width),
        "profile_fast": jnp.zeros((width,), jnp.float32),
        "profile_slow": jnp.zeros((width,), jnp.float32),
        "level_fast": jnp.zeros((), jnp.float32),
        "level_slow": jnp.zeros((), jnp.float32),
        "peak_fast": jnp.zeros((), jnp.float32),
        "peak_slow": jnp.zeros((), jnp.float32),
    }


def _slow_rate(count):
    """The long-run averaging rate, the one the observation statistics themselves use."""
    return 1.0 / jnp.minimum(count + 1.0, jnp.float32(C.NORM_HORIZON))


def _unless_blank(stats: dict, blank, fresh: dict) -> dict:
    """Store updated entries unless the observation was dropped out."""
    return {
        **stats,
        **{key: jnp.where(blank, stats[key], value) for key, value in fresh.items()},
    }


def vector(stats: dict, x, blank):
    """Update the vector detector and say whether it fired.

    Args:
        stats: Running statistics before this observation is folded in.
        x: The presented observation, a vector.
        blank: Whether the observation is a dropped out one.

    Returns:
        ``(statistics with the detector's entries updated, whether it fired)``.
    """
    magnitude = jnp.abs(x)
    typical = jnp.mean(magnitude)
    shape = jnp.log(magnitude + C.CHANGE_FLOOR * typical + 1e-30)
    shape = shape - jnp.mean(shape)
    level = jnp.log(typical + 1e-30)
    profile_rate = 1.0 / jnp.minimum(
        stats["count"] + 1.0, jnp.float32(C.CHANGE_PROFILE_HORIZON)
    )
    level_rate = 1.0 / jnp.minimum(
        stats["count"] + 1.0, jnp.float32(C.CHANGE_LEVEL_HORIZON)
    )
    slow_rate = _slow_rate(stats["count"])
    fresh = {
        "profile_fast": stats["profile_fast"]
        + profile_rate * (shape - stats["profile_fast"]),
        "profile_slow": stats["profile_slow"]
        + slow_rate * (shape - stats["profile_slow"]),
        "level_fast": stats["level_fast"] + level_rate * (level - stats["level_fast"]),
        "level_slow": stats["level_slow"] + slow_rate * (level - stats["level_slow"]),
    }
    moved = jnp.sqrt(
        jnp.mean(jnp.square(fresh["profile_fast"] - fresh["profile_slow"]))
    )
    shifted = jnp.abs(fresh["level_fast"] - fresh["level_slow"])
    fired = (
        (stats["count"] >= C.CHANGE_WARMUP)
        & jnp.logical_not(blank)
        & ((moved > C.CHANGE_PROFILE) | (shifted > C.CHANGE_LEVEL))
    )
    return _unless_blank(stats, blank, fresh), fired


def image(stats: dict, x, blank):
    """Update the image detector and say whether it fired.

    Args:
        stats: Running statistics before this observation is folded in.
        x: The presented image.
        blank: Whether the observation is a dropped out one.

    Returns:
        ``(statistics with the detector's entries updated, whether it fired)``.
    """
    level = jnp.log(jnp.max(jnp.abs(x)) + 1e-20)
    fast_rate = 1.0 / jnp.minimum(
        stats["count"] + 1.0, jnp.float32(C.CHANGE_PEAK_HORIZON)
    )
    fast = stats["peak_fast"] + fast_rate * (level - stats["peak_fast"])
    slow = stats["peak_slow"] + _slow_rate(stats["count"]) * (
        level - stats["peak_slow"]
    )
    fired = (
        (stats["count"] >= C.CHANGE_WARMUP)
        & jnp.logical_not(blank)
        & (jnp.abs(fast - slow) > C.CHANGE_PEAK)
    )
    return _unless_blank(stats, blank, {"peak_fast": fast, "peak_slow": slow}), fired


def restart(stats: dict, fired) -> dict:
    """Return the statistics of a run that has just begun if ``fired``, else ``stats``.

    The warm-up of the detectors counts from the restarted statistics, so a
    change cannot fire them twice.
    """
    fresh = statistics(stats["mean"].shape[0])
    return {key: jnp.where(fired, fresh[key], value) for key, value in stats.items()}
