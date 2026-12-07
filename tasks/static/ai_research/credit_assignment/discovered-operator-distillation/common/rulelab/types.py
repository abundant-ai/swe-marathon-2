"""Step inputs, the target-rule protocol, and episode batches.

A target rule never sees states. It sees each episode as a sequence of scalar
step inputs (see ``FIELDS``) plus the bootstrap values after the last
transition, and returns a target G_t and a weight w_t for every step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

FIELDS: tuple[str, ...] = ("r", "g", "pi", "mu", "q", "v", "u", "m")
"""Per-step inputs, in a fixed order: reward, discount, pi(a|x), mu(a|x), Q(x,a), E_pi Q, E_mu Q, max Q."""

BOOTSTRAP: tuple[str, ...] = ("v", "u", "m")
"""Inputs defined at the state after the last transition."""


@dataclass(frozen=True)
class StepInputs:
    """One batch of B episodes as step inputs, right-padded to a common length T.

    Episode b occupies steps ``0 .. lengths[b] - 1``. Positions at or after its
    length are padding: ``mask`` is False there and the field values carry no
    meaning. ``v_end``, ``u_end`` and ``m_end`` are the bootstrap values at the
    state reached after the episode's last transition; they are 0 when that
    state is terminal.

    Attributes:
        r, g, pi, mu, q, v, u, m: float64 arrays of shape ``(B, T)``.
        v_end, u_end, m_end: float64 arrays of shape ``(B,)``.
        mask: bool array of shape ``(B, T)``; True on real steps.
    """

    r: np.ndarray
    g: np.ndarray
    pi: np.ndarray
    mu: np.ndarray
    q: np.ndarray
    v: np.ndarray
    u: np.ndarray
    m: np.ndarray
    v_end: np.ndarray
    u_end: np.ndarray
    m_end: np.ndarray
    mask: np.ndarray

    @property
    def shape(self) -> tuple[int, int]:
        """``(B, T)``: number of episodes and padded length."""
        return self.r.shape  # type: ignore[return-value]

    @property
    def lengths(self) -> np.ndarray:
        """Number of real steps in each episode, shape ``(B,)``, int64."""
        return self.mask.sum(axis=1).astype(np.int64)

    def field(self, name: str) -> np.ndarray:
        """Return the ``(B, T)`` array of a step field by name (one of ``FIELDS``)."""
        if name not in FIELDS:
            raise KeyError(name)
        return getattr(self, name)

    def end(self, name: str) -> np.ndarray:
        """Return the ``(B,)`` bootstrap array of ``v``, ``u`` or ``m``."""
        if name not in BOOTSTRAP:
            raise KeyError(name)
        return getattr(self, f"{name}_end")

    def to_arrays(self) -> dict[str, np.ndarray]:
        """All arrays by attribute name, for saving with ``np.savez``."""
        names = (*FIELDS, "v_end", "u_end", "m_end", "mask")
        return {n: getattr(self, n) for n in names}

    @staticmethod
    def from_arrays(arrays: dict[str, np.ndarray]) -> StepInputs:
        """Rebuild and validate step inputs from ``to_arrays`` output.

        Raises:
            ValueError: An array is missing or has the wrong shape or type.
        """
        try:
            mask = np.asarray(arrays["mask"], dtype=bool)
            fields = {n: np.ascontiguousarray(arrays[n], dtype=np.float64) for n in FIELDS}
            ends = {f"{n}_end": np.ascontiguousarray(arrays[f"{n}_end"], dtype=np.float64) for n in BOOTSTRAP}
        except KeyError as exc:
            raise ValueError(f"missing step input {exc}") from exc
        if mask.ndim != 2:
            raise ValueError("mask must have shape (B, T)")
        for name, value in fields.items():
            if value.shape != mask.shape:
                raise ValueError(f"field {name} has shape {value.shape}, expected {mask.shape}")
        for name, value in ends.items():
            if value.shape != mask.shape[:1]:
                raise ValueError(f"{name} has shape {value.shape}, expected {mask.shape[:1]}")
        return StepInputs(**fields, **ends, mask=mask)

    def take(self, rows: np.ndarray | slice) -> StepInputs:
        """A new ``StepInputs`` holding only the selected episodes (rows)."""
        return StepInputs(**{n: getattr(self, n)[rows] for n in self.to_arrays()})


class TargetRule(Protocol):
    """A multi-step value-target rule.

    ``targets`` receives a batch of episodes and returns ``(G, w)``, two float64
    arrays of shape ``(B, T)``. G_t and w_t may depend only on the step inputs
    of the same episode from step t to its end, including the bootstrap values.
    Weights lie in [0, 1]. Outputs at padded positions are ignored.
    """

    def targets(self, steps: StepInputs) -> tuple[np.ndarray, np.ndarray]:
        """Return targets G and weights w, each of shape (B, T), for a batch of B episodes."""
        ...


@dataclass(frozen=True)
class EpisodeBatch:
    """Raw episodes from one batch, right-padded to the longest episode.

    Attributes:
        states: int64 ``(B, T + 1)``; ``states[b, t]`` is x_t for t <= length,
            -1 for a terminal state and for padding.
        actions: int64 ``(B, T)``; -1 on padding.
        rewards: float64 ``(B, T)``; 0 on padding.
        discounts: float64 ``(B, T)``; gamma, or 0 after a terminal transition; 0 on padding.
        lengths: int64 ``(B,)``; number of transitions of each episode.
    """

    states: np.ndarray
    actions: np.ndarray
    rewards: np.ndarray
    discounts: np.ndarray
    lengths: np.ndarray

    @property
    def num_steps(self) -> int:
        """Total number of environment transitions in the batch."""
        return int(self.lengths.sum())

    @property
    def mask(self) -> np.ndarray:
        """bool ``(B, T)``; True on real transitions."""
        return np.arange(self.actions.shape[1])[None, :] < self.lengths[:, None]
