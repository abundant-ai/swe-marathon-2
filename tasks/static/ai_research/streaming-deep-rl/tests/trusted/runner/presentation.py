"""How a task is presented to the learner.

A presentation changes how observations, rewards and actions look without
changing the task itself. It can reorder observation dimensions (image
channels for images), append uninformative noise dimensions, multiply
observations and rewards by constants, blank out whole observations at random,
pay rewards some steps late, and relabel actions. A presentation can also be
replaced by another one at a step of the run. A drawn presentation always
reorders, pads and rescales, and adds exactly one of three hard conditions
(``REGIMES``). Returns are always logged in the
task's own units.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from runner.specs import ActionSpec, ObservationSpec

MAX_EXTRA = 4
SCALE_DECADES = 2.0
MAX_DELAY = 10
MAX_BLANK = 0.2
CHANGE_WINDOW = (0.3, 0.6)


@dataclass(frozen=True)
class Presentation:
    """A fixed transformation applied for the whole of one run.

    Attributes:
        order: Permutation of the padded observation's last axis.
        extra: Number of noise dimensions (or channels) appended before
            reordering.
        observation_scale: Constant multiplied into every observation value.
        reward_scale: Constant multiplied into every reward.
        blank: Probability that an observation is replaced by zeros.
        delay: Number of steps by which rewards are paid late.
        action_order: For continuous actions, the task's action dimension
            ``i`` receives the learner's dimension ``action_order[i]``. For
            discrete actions, the learner's action ``a`` is sent to the task
            as ``action_order[a]``. ``None`` leaves actions as they are.
        action_sign: For continuous actions, a factor of 1 or -1 per task
            dimension applied after reordering. ``None`` applies none.
        change_step: Step at which ``after`` replaces this presentation, or
            ``None`` if it holds for the whole run.
        after: The presentation in force from ``change_step`` on.
    """

    order: tuple[int, ...]
    extra: int
    observation_scale: float
    reward_scale: float
    blank: float = 0.0
    delay: int = 0
    action_order: tuple[int, ...] | None = None
    action_sign: tuple[float, ...] | None = None
    change_step: int | None = None
    after: Presentation | None = None

    def at(self, step: int) -> Presentation:
        """Return the presentation in force at ``step`` of the run."""
        if (
            self.after is not None
            and self.change_step is not None
            and step >= self.change_step
        ):
            return self.after
        return self

    def action(self, action: np.ndarray) -> np.ndarray:
        """Translate the learner's action into the task's own action."""
        if self.action_order is None:
            return action
        if action.ndim == 0:
            return np.asarray(self.action_order[int(action)], dtype=action.dtype)
        mapped = action[list(self.action_order)]
        if self.action_sign is not None:
            mapped = mapped * np.asarray(self.action_sign, dtype=action.dtype)
        return np.ascontiguousarray(mapped, dtype=action.dtype)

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
        presented = observation[..., list(self.order)] * np.float32(
            self.observation_scale
        )
        if self.blank and rng.random() < self.blank:
            presented = np.zeros_like(presented)
        return np.ascontiguousarray(presented, dtype=np.float32)

    def reward(self, reward: float) -> float:
        """Scale one raw reward."""
        return reward * self.reward_scale


def identity(base: ObservationSpec) -> Presentation:
    """Return the presentation that leaves a task unchanged."""
    return Presentation(tuple(range(base.shape[-1])), 0, 1.0, 1.0)


REGIMES = ("dropouts", "late_rewards", "change")
MIN_DELAY = 3
MIN_BLANK = 0.1


def sample(
    base: ObservationSpec,
    rng: np.random.Generator,
    max_extra: int = MAX_EXTRA,
    scale_decades: float = SCALE_DECADES,
    action: ActionSpec | None = None,
    total_steps: int | None = None,
    max_delay: int = MAX_DELAY,
    max_blank: float = MAX_BLANK,
    regime: str | None = None,
) -> Presentation:
    """Draw a random presentation of the kind the learner will be used under.

    Every draw reorders, pads and rescales. On top of that a run has exactly
    one hard condition, its regime: ``"dropouts"``, ``"late_rewards"`` or
    ``"change"``.

    Args:
        base: Raw observation shape of the task.
        rng: Random generator; the same generator state gives the same draw.
        max_extra: Largest number of noise dimensions to append (inclusive).
        scale_decades: Observation and reward scales are drawn log-uniformly
            from ``10 ** [-scale_decades, scale_decades]``.
        action: The task's action space. Without it only the order, padding
            and scales are drawn and there is no regime.
        total_steps: Run length, needed to place the change.
        max_delay: In the late-rewards regime, rewards are paid late by a
            number of steps drawn uniformly from ``MIN_DELAY`` to this value
            (inclusive).
        max_blank: In the dropouts regime, the probability that an
            observation is replaced by zeros is drawn uniformly from
            ``MIN_BLANK`` to this value.
        regime: One of ``REGIMES``, or ``None`` to draw one uniformly. In the
            change regime the presentation is replaced once, at a step drawn
            uniformly from ``CHANGE_WINDOW`` of the run length, by one with a
            new order, new scales and relabelled actions.

    Returns:
        A presentation, with its replacement in the change regime.

    Raises:
        ValueError: ``regime`` is not one of ``REGIMES``.
    """
    extra = int(rng.integers(0, max_extra + 1))
    width = base.shape[-1] + extra

    def scale() -> float:
        return float(10.0 ** rng.uniform(-scale_decades, scale_decades))

    first = Presentation(
        tuple(int(i) for i in rng.permutation(width)), extra, scale(), scale()
    )
    if action is None:
        return first
    if regime is None:
        regime = REGIMES[int(rng.integers(len(REGIMES)))]
    if regime == "dropouts":
        return replace(first, blank=float(rng.uniform(MIN_BLANK, max_blank)))
    if regime == "late_rewards":
        return replace(first, delay=int(rng.integers(MIN_DELAY, max_delay + 1)))
    if regime != "change":
        raise ValueError(f"unknown regime {regime!r}; choose from {REGIMES}")
    if total_steps is None:
        raise ValueError("the change regime needs the run length")
    change_step = int(rng.uniform(*CHANGE_WINDOW) * total_steps)
    if action.kind == "discrete":
        action_order = tuple(int(i) for i in rng.permutation(action.num_actions))
        action_sign = None
    else:
        size = int(np.prod(action.shape))
        action_order = tuple(int(i) for i in rng.permutation(size))
        action_sign = tuple(float(v) for v in rng.choice([-1.0, 1.0], size))
    after = replace(
        first,
        order=tuple(int(i) for i in rng.permutation(width)),
        observation_scale=scale(),
        reward_scale=scale(),
        action_order=action_order,
        action_sign=action_sign,
    )
    return replace(first, change_step=change_step, after=after)


def regime_of(presentation: Presentation) -> str | None:
    """Name the hard condition a presentation carries, or ``None`` if it has none."""
    if presentation.after is not None:
        return "change"
    if presentation.delay:
        return "late_rewards"
    if presentation.blank:
        return "dropouts"
    return None
