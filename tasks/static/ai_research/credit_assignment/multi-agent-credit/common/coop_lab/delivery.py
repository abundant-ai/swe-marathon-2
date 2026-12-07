"""Reward delivery: how the team's per-step reward reaches the episode.

The per-step reward r_t is never shown. The episode's ``rewards`` field holds
what is delivered:

* ``immediate``: r_t at step t.
* ``delayed``: r_t at step min(t + D, T − 1).
* ``windowed``: the rewards of each block of K steps at the block's last
  step, or at T − 1 for an unfinished block.
* ``episodic``: everything at the last step T − 1.

A reward earned at step t and delivered at step t' is scaled by γ^(t − t'),
so the discounted return Σ_t γ^t (delivered)_t equals Σ_t γ^t r_t in every
mode.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

DeliveryMode = Literal["immediate", "delayed", "windowed", "episodic"]


@dataclass(frozen=True)
class Delivery:
    """A delivery mode.

    Attributes:
        mode: One of ``immediate``, ``delayed``, ``windowed``, ``episodic``.
        delay: D for ``delayed``, at least 1.
        window: K for ``windowed``, at least 2.
    """

    mode: DeliveryMode = "immediate"
    delay: int = 0
    window: int = 1

    def __post_init__(self) -> None:
        """Reject inconsistent parameters."""
        if self.mode == "delayed" and self.delay < 1:
            raise ValueError("delayed delivery needs delay >= 1")
        if self.mode == "windowed" and self.window < 2:
            raise ValueError("windowed delivery needs window >= 2")
        if self.mode not in ("immediate", "delayed", "windowed", "episodic"):
            raise ValueError(f"unknown delivery mode {self.mode!r}")


def delivery_steps(length: int, delivery: Delivery) -> np.ndarray:
    """Step at which each step's reward is delivered, shape ``(length,)``."""
    t = np.arange(length)
    last = length - 1
    if delivery.mode == "immediate":
        return t
    if delivery.mode == "delayed":
        return np.minimum(t + delivery.delay, last)
    if delivery.mode == "windowed":
        K = delivery.window
        return np.minimum((t // K + 1) * K - 1, last)
    return np.full(length, last)


def deliver(rewards: np.ndarray, gamma: float, delivery: Delivery) -> np.ndarray:
    """Delivered rewards of one episode.

    Args:
        rewards: ``(T,)`` per-step rewards r_t.
        gamma: Discount factor.
        delivery: Delivery mode.

    Returns:
        ``(T,)`` delivered rewards with the same discounted return.
    """
    T = len(rewards)
    if T == 0:
        return rewards.copy()
    when = delivery_steps(T, delivery)
    scaled = rewards * gamma ** (np.arange(T) - when).astype(np.float64)
    out = np.zeros(T)
    np.add.at(out, when, scaled)
    return out
