"""The step-size schedule within an increment."""

from .config import LoadBalancingConfig


def step_size_at(
    config: LoadBalancingConfig, epoch: int, epochs_per_increment: int
) -> float:
    """Return the step size for one epoch of an increment.

    The schedule restarts with every increment.

    Args:
        config: Supplies the initial step size, the factor and the milestones.
        epoch: Zero-based epoch index within the increment.
        epochs_per_increment: Length of an increment in epochs.

    Returns:
        The initial step size times the decay factor once per milestone
        reached: 0.1, then 0.02 from epoch 6, 0.004 from 12 and 0.0008
        from 16 for the defaults and the task's 20 epochs (60, 120 and 160
        of the paper's 200).
    """
    reached = sum(
        1
        for fraction in config.milestones
        if epoch >= round(fraction * epochs_per_increment)
    )
    return config.step_size * config.decay_factor**reached
