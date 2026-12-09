"""Sensor noise: observations that never repeat exactly.

``with_sensor_noise`` makes an instance with random-projection features report each visited state
through a noisy sensor. At every time step the sampler draws one Gaussian vector ξ and adds it to
the state's embedding ψ(s) in every action's row, so the same state is never observed twice with
the same features. The MDP, the policies and the feature map itself are unchanged: Q^π, d_μ and the
best linear fit are those of the noise-free features, which is what the measurements use.
"""

from __future__ import annotations

import dataclasses

import numpy as np

from ..mdp import Instance

__all__ = ["with_sensor_noise"]


def with_sensor_noise(instance: Instance, sigma: float) -> Instance:
    """The instance observed through Gaussian sensor noise of total standard deviation ``sigma``.

    Each step's noise is ξ ~ N(0, σ²/k I_k) for the k slots of the random-projection embedding, so
    E‖ξ‖² = σ² against ‖ψ(s)‖ = 1. It is independent across steps and of everything else, and the
    same ξ enters every action's row of that step. Rewards, transitions, policies and the feature map
    used for measurement do not change.

    Args:
        instance: An instance with ``"random"`` features (every slot active in every row).
        sigma: Noise level, positive.

    Returns:
        A validated instance whose ``sample_episodes`` output carries the noise.

    Raises:
        ValueError: Non-random features, or a nonpositive ``sigma``.
    """
    if instance.features.kind != "random":
        raise ValueError("sensor noise applies to random-projection features")
    if not (np.isfinite(sigma) and sigma > 0.0):
        raise ValueError("sigma must be positive")
    out = dataclasses.replace(instance, name=f"{instance.name}+noise{sigma:g}",
                              params={**instance.params, "sensor_noise": float(sigma)},
                              observation_noise=float(sigma))
    out.validate()
    return out
