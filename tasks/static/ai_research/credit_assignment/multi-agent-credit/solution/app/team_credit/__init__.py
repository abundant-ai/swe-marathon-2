"""Model-based agent-and-time credit assignment.

``make_learner(spec, mode)`` returns a learner that fits an empirical model
of the game from its episodes (states, joint actions, recovered per-step
rewards, next states), evaluates the target policy on it, and reads Shapley
and counterfactual credit off the model's action values.
"""

from __future__ import annotations

from coop_lab.types import GameSpec, Mode
from team_credit.learner import ModelBasedLearner


def make_learner(spec: GameSpec, mode: Mode) -> ModelBasedLearner:
    """Create a fresh learner for one game instance."""
    if mode not in ("evaluation", "control"):
        raise ValueError(f"unknown mode {mode!r}")
    return ModelBasedLearner(spec, mode)


__all__ = ["make_learner"]
