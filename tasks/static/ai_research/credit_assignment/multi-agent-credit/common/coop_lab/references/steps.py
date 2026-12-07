"""Flatten a batch of episodes into aligned per-step arrays."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from coop_lab.types import Episode


@dataclass(frozen=True)
class Steps:
    """Per-step arrays of one or more episodes, concatenated.

    Attributes:
        phi: ``(n, d_s)`` state features at t.
        psi: ``(n, N, d_o)`` observation features at t.
        phi_next: ``(n, d_s)`` state features at t + 1.
        psi_next: ``(n, N, d_o)`` observation features at t + 1.
        actions: ``(n, N)`` actions.
        rewards: ``(n,)`` delivered rewards.
        discounts: ``(n,)`` discounts.
        behavior: ``(n, N, A)`` behavior distributions at t.
        target: ``(n, N, A)`` target distributions at t, or ``None``.
        target_next: ``(n, N, A)`` target distributions at t + 1, or ``None``.
        offsets: ``(E + 1,)`` start of each episode's rows, then n.
    """

    phi: np.ndarray
    psi: np.ndarray
    phi_next: np.ndarray
    psi_next: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    discounts: np.ndarray
    behavior: np.ndarray
    target: np.ndarray | None
    target_next: np.ndarray | None
    offsets: np.ndarray


def flatten(episodes: Sequence[Episode]) -> Steps:
    """Concatenate episodes' transitions; target fields are ``None`` if any episode lacks them."""
    has_target = all(e.target_probs is not None for e in episodes)
    lengths = [len(e.actions) for e in episodes]
    return Steps(
        phi=np.concatenate([e.states[:-1] for e in episodes]),
        psi=np.concatenate([e.observations[:-1] for e in episodes]),
        phi_next=np.concatenate([e.states[1:] for e in episodes]),
        psi_next=np.concatenate([e.observations[1:] for e in episodes]),
        actions=np.concatenate([e.actions for e in episodes]).astype(np.int64),
        rewards=np.concatenate([e.rewards for e in episodes]),
        discounts=np.concatenate([e.discounts for e in episodes]),
        behavior=np.concatenate([e.behavior_probs[:-1] for e in episodes]),
        target=np.concatenate([e.target_probs[:-1] for e in episodes]) if has_target else None,
        target_next=np.concatenate([e.target_probs[1:] for e in episodes]) if has_target else None,
        offsets=np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64),
    )
