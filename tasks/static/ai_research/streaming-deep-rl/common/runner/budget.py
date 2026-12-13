"""Parameter budgets: the size of a fixed baseline network for a given task shape."""

from __future__ import annotations

import math

from runner.specs import ActionSpec, ObservationSpec

HIDDEN = 128
CONV_FILTERS = 16
CONV_KERNEL = 3


def _dense(n_in: int, n_out: int) -> int:
    """Count the weights and biases of one fully connected layer."""
    return (n_in + 1) * n_out


def _trunk_inputs(obs: ObservationSpec) -> tuple[int, int]:
    """Return the conv parameter count and the width of the flattened features.

    Vector observations have no conv layer, so the first number is zero and the
    second is the observation length. Image observations of shape (H, W, C)
    pass through one valid 3x3 convolution.
    """
    if len(obs.shape) == 3:
        height, width, channels = obs.shape
        conv = (CONV_KERNEL * CONV_KERNEL * channels + 1) * CONV_FILTERS
        flat = (height - CONV_KERNEL + 1) * (width - CONV_KERNEL + 1) * CONV_FILTERS
        return conv, flat
    return 0, math.prod(obs.shape)


def param_budget(obs: ObservationSpec, act: ActionSpec) -> int:
    """Return the trainable-parameter budget for a task of this shape.

    The budget equals the parameter count of a fixed baseline design: for
    continuous actions, a policy network (mean and standard-deviation heads)
    plus a value network; for discrete actions, one action-value network.
    Called by the runner to fill ``RunConfig.param_budget``.

    Args:
        obs: Observation shape as presented to the learner.
        act: Action space as presented to the learner.

    Returns:
        Maximum number of trainable scalar parameters.
    """
    conv, flat = _trunk_inputs(obs)
    if act.kind == "discrete":
        if conv:
            return conv + _dense(flat, HIDDEN) + _dense(HIDDEN, act.num_actions)
        return (
            _dense(flat, HIDDEN)
            + _dense(HIDDEN, HIDDEN)
            + _dense(HIDDEN, act.num_actions)
        )
    action_dim = math.prod(act.shape)
    trunk = conv + _dense(flat, HIDDEN) + _dense(HIDDEN, HIDDEN)
    policy = trunk + 2 * _dense(HIDDEN, action_dim)
    value = trunk + _dense(HIDDEN, 1)
    return policy + value
