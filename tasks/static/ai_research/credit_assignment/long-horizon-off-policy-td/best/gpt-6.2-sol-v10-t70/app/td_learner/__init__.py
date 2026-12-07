"""Episode-model planning and linear distillation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from .learner import Learner

if TYPE_CHECKING:
    from credit_lab.types import EnvSpec

__all__ = ["Learner", "make_learner"]


def make_learner(spec: EnvSpec, mode: Literal["evaluation", "control"]) -> Learner:
    """Make a fresh learner; the seed does not enter any decision or setting."""
    return Learner(spec, mode)
