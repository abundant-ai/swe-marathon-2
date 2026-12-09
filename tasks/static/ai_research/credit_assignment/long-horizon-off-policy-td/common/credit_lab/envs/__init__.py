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
from .exogenous import with_exogenous
from .random_mdps import sparse_random
from .sensor_noise import with_sensor_noise

__all__ = ["baird", "discount_chain", "key_door", "kolter", "public_instances",
           "random_counterexample", "semi_gradient_unstable", "sparse_random", "two_state", "umbrella",
           "with_exogenous", "with_sensor_noise"]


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
        with_exogenous(key_door(100, 3, 0.2, 0.99, 0.3, "aliased", seed=6), num_states=32, seed=7),
        with_exogenous(umbrella(80, 2, 1.0, 0.99, 0.3, "tile", seed=8), num_states=24, active=3, seed=9),
        with_sensor_noise(sparse_random(400, 4, feature="random", random_dim=32, policy_classes=4, seed=10,
                                        horizon=500), 0.3),
        baird(6, 0.99),
        two_state(0.99),
        kolter(0.99),
        random_counterexample(seed=0),
    ]
