"""How a task is presented to the learner: order, scale and extra dimensions.

A presentation changes how observations and rewards look without changing the
task itself. It can reorder observation dimensions (image channels for
images), append uninformative noise dimensions, and multiply observations and
rewards by constants. Returns are always logged in the task's own units.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from runner.specs import ObservationSpec


@dataclass(frozen=True)
class Presentation:
    """A fixed transformation applied for the whole of one run.

    Attributes:
        order: Permutation of the padded observation's last axis.
        extra: Number of noise dimensions (or channels) appended before
            reordering.
        observation_scale: Constant multiplied into every observation value.
        reward_scale: Constant multiplied into every reward.
    """

    order: tuple[int, ...]
    extra: int
    observation_scale: float
    reward_scale: float

    def spec(self, base: ObservationSpec) -> ObservationSpec:
        """Return the observation shape the learner sees for ``base``."""
        return ObservationSpec(base.shape[:-1] + (base.shape[-1] + self.extra,))

    def observe(self, observation: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """Transform one raw float32 observation into its presented form.

        Args:
            observation: Raw observation from the task.
            rng: Source of the noise values for the extra dimensions.

        Returns:
            A new float32 array with noise appended on the last axis, the last
            axis reordered, and every value scaled.
        """
        if self.extra:
            noise_shape = observation.shape[:-1] + (self.extra,)
            if observation.ndim == 3:
                noise = (rng.random(noise_shape) < 0.1).astype(np.float32)
            else:
                noise = rng.uniform(-1.0, 1.0, noise_shape).astype(np.float32)
            observation = np.concatenate([observation, noise], axis=-1)
        presented = observation[..., list(self.order)] * np.float32(self.observation_scale)
        return np.ascontiguousarray(presented, dtype=np.float32)

    def reward(self, reward: float) -> float:
        """Scale one raw reward."""
        return reward * self.reward_scale


def identity(base: ObservationSpec) -> Presentation:
    """Return the presentation that leaves a task unchanged."""
    return Presentation(tuple(range(base.shape[-1])), 0, 1.0, 1.0)


def sample(
    base: ObservationSpec,
    rng: np.random.Generator,
    max_extra: int = 4,
    scale_decades: float = 2.0,
) -> Presentation:
    """Draw a random presentation for robustness experiments.

    Args:
        base: Raw observation shape of the task.
        rng: Random generator; the same generator state gives the same draw.
        max_extra: Largest number of noise dimensions to append (inclusive).
        scale_decades: Observation and reward scales are drawn log-uniformly
            from ``10 ** [-scale_decades, scale_decades]``.

    Returns:
        A presentation with a random order, padding and scales.
    """
    extra = int(rng.integers(0, max_extra + 1))
    order = tuple(int(i) for i in rng.permutation(base.shape[-1] + extra))
    observation_scale = float(10.0 ** rng.uniform(-scale_decades, scale_decades))
    reward_scale = float(10.0 ** rng.uniform(-scale_decades, scale_decades))
    return Presentation(order, extra, observation_scale, reward_scale)
