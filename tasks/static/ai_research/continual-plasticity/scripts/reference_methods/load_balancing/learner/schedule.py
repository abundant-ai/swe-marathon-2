"""The step-size schedule within an increment."""

import math

from .config import LoadBalancingConfig


def step_size_at(
    config: LoadBalancingConfig, epoch: int, epochs_per_increment: int
) -> float:
    """Return the step size for one epoch of an increment.

    The schedule restarts with every increment and is the base system's: a
    milestone at fraction ``f`` of ``E`` epochs takes effect at epoch
    ``ceil(f * E)``, and one that falls at epoch ``E`` or later never applies.

    Args:
        config: Supplies the initial step size, the factor and the milestones.
        epoch: Zero-based epoch index within the increment.
        epochs_per_increment: Length of an increment in epochs.

    Returns:
        The initial step size times the decay factor once per milestone in
        effect: 0.1, 0.02 and 0.004 for the task's 3 epochs, where the third
        drop is not reached (drops at 60, 120 and 160 of the paper's 200).
    """
    reached = sum(
        1
        for fraction in config.milestones
        if epoch >= math.ceil(round(fraction * epochs_per_increment, 9))
    )
    return config.step_size * config.decay_factor**reached
