"""Gradient tree-backup TD (GTB-TDC) for off-policy action values with linear features."""

from .learner import GTBLearner, make_learner

__all__ = ["GTBLearner", "make_learner"]
