"""Environment families and the public instance set."""

from __future__ import annotations

from ..mdp import Instance
from .corridors import discount_chain, key_door, umbrella
from .counterexamples import (
    baird,
    kolter,
    random_counterexample,
    semi_gradient_unstable,
    two_state,
)
from .random_mdps import sparse_random

__all__ = ["baird", "discount_chain", "key_door", "kolter", "public_instances",
           "random_counterexample", "semi_gradient_unstable", "sparse_random", "two_state", "umbrella"]


def public_instances() -> list[Instance]:
    """A small, varied set of instances for development.

    Covers every family and feature kind at moderate sizes. The builders
    accept the full parameter ranges of the task description, which these few
    instances do not cover, so do not tune to them alone.

    Returns:
        Validated instances, in a fixed order.
    """
    return [
        key_door(50, 2, 0.0, 0.99, 0.3, "one_hot"),
        key_door(200, 4, 0.5, 0.995, 0.5, "tile", seed=1),
        key_door(100, 3, 0.2, 0.99, 0.3, "aliased", seed=2),
        umbrella(50, 2, 1.0, 0.99, 0.3, "one_hot"),
        umbrella(100, 3, 1.0, 0.99, 0.4, "random", seed=3, random_dim=32),
        discount_chain(4, 60, 0.0, 0.98, 0.3, "one_hot"),
        discount_chain(6, 200, 0.1, 0.995, 0.3, "tile", seed=4),
        sparse_random(200, 3, feature="one_hot", horizon=500),
        sparse_random(1000, 4, feature="tile", seed=5, horizon=1000),
        baird(6, 0.99),
        two_state(0.99),
        kolter(0.99),
        random_counterexample(seed=0),
    ]
