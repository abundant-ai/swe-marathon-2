"""Game instances: a game plus features, policies, delivery, and a seed.

An ``Instance`` is a plain description; ``materialize`` builds everything a
run needs. ``PUBLIC_INSTANCES`` holds named instances of every family for
experiments; ``public_instance(name)`` returns one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from coop_lab.delivery import Delivery
from coop_lab.families import make_game
from coop_lab.features import FeatureMaps, make_features
from coop_lab.game import TeamGame
from coop_lab.policies import epsilon_soft, mix, random_policy
from coop_lab.types import GameSpec


@dataclass(frozen=True)
class Instance:
    """Everything that defines one run's environment.

    Attributes:
        family: Game family name.
        params: Keyword parameters of the family builder.
        state_features: ``one_hot``, ``factored``, or ``aliased``.
        obs_features: ``one_hot`` or ``random`` (partially observed games).
        feature_dim: Dimension of ``aliased`` state features.
        obs_dim: Dimension of ``random`` observation features.
        alias: Fraction of aliased states.
        delivery: Reward delivery.
        epsilon: Behavior ε of each agent (length N), or one value for all.
        behavior_source: ``target`` (ε-soft target) or ``older`` (ε-soft of a
            policy halfway between the target and another random policy).
        target_temperature: Temperature of the random target policy's logits.
        seed: Seed of features, policies, and the learner's ``GameSpec``.
    """

    family: str
    params: dict = field(default_factory=dict)
    state_features: str = "one_hot"
    obs_features: str = "one_hot"
    feature_dim: int = 64
    obs_dim: int = 16
    alias: float = 0.25
    delivery: Delivery = Delivery()
    epsilon: tuple[float, ...] | float = 0.2
    behavior_source: str = "target"
    target_temperature: float = 1.0
    seed: int = 0


@dataclass(frozen=True)
class Materialized:
    """A built instance.

    Attributes:
        instance: The description it was built from.
        game: The game.
        features: Feature tables.
        target: ``(N, O, A)`` target policy (evaluation mode).
        behavior: ``(N, O, A)`` behavior policy (evaluation mode).
        epsilon: ``(N,)`` behavior ε per agent.
        spec: The learner's ``GameSpec``.
    """

    instance: Instance
    game: TeamGame
    features: FeatureMaps
    target: np.ndarray
    behavior: np.ndarray
    epsilon: np.ndarray
    spec: GameSpec


def materialize(instance: Instance) -> Materialized:
    """Build the game, features, policies, and spec of an instance."""
    game = make_game(instance.family, **instance.params)
    rng = np.random.default_rng(instance.seed + 7919)
    features = make_features(game, instance.state_features, instance.obs_features, instance.feature_dim,
                             instance.obs_dim, instance.alias, instance.seed)
    target = random_policy(game, rng, instance.target_temperature)
    epsilon = np.broadcast_to(np.asarray(instance.epsilon, dtype=np.float64), (game.num_agents,)).copy()
    source = target if instance.behavior_source == "target" else mix(target, random_policy(game, rng), 0.5)
    if instance.behavior_source not in ("target", "older"):
        raise ValueError(f"unknown behavior source {instance.behavior_source!r}")
    behavior = epsilon_soft(source, epsilon)
    spec = GameSpec(num_agents=game.num_agents, num_actions=game.num_actions, state_dim=features.states.shape[1],
                    obs_dim=features.observations.shape[2], gamma=game.gamma, seed=instance.seed)
    return Materialized(instance, game, features, target, behavior, epsilon, spec)


PUBLIC_INSTANCES: dict[str, Instance] = {
    "climb-small": Instance("climb", {"num_agents": 2, "num_actions": 3, "penalty": 30.0, "stages": 5, "gamma": 0.99},
                            epsilon=0.2, seed=1),
    "climb-penalty-delayed": Instance("climb", {"num_agents": 3, "num_actions": 3, "penalty": 50.0, "stages": 40,
                                                "variant": "penalty", "gamma": 0.99},
                                      delivery=Delivery("delayed", delay=10), epsilon=(0.1, 0.3, 0.5), seed=2),
    "climb-wide": Instance("climb", {"num_agents": 6, "num_actions": 4, "penalty": 20.0, "stages": 20},
                           state_features="factored", delivery=Delivery("windowed", window=5), epsilon=0.3, seed=3),
    "relay-short": Instance("relay", {"num_agents": 3, "length": 10, "distractors": 1}, epsilon=0.2, seed=4),
    "relay-long": Instance("relay", {"num_agents": 4, "length": 100, "distractors": 2},
                           state_features="factored", delivery=Delivery("episodic"), epsilon=0.3, seed=5),
    "relay-three-actions": Instance("relay", {"num_agents": 3, "length": 30, "distractors": 0, "num_actions": 3},
                                    delivery=Delivery("delayed", delay=20), epsilon=(0.1, 0.4, 0.2), seed=6),
    "coalition-complements": Instance("coalition", {"num_agents": 3, "structure": "complements", "rounds": 8},
                                      epsilon=0.3, seed=7),
    "coalition-substitutes-noisy": Instance("coalition", {"num_agents": 4, "structure": "substitutes", "rounds": 20,
                                                          "noise": 0.5},
                                            delivery=Delivery("windowed", window=4), epsilon=0.2, seed=8),
    "coalition-null-older": Instance("coalition", {"num_agents": 5, "structure": "null", "rounds": 10},
                                     state_features="factored", epsilon=0.1, behavior_source="older", seed=9),
    "grid-pairs": Instance("coupled_grid", {"num_agents": 2, "cells": 4, "degree": 1, "horizon": 30},
                           epsilon=0.2, seed=10),
    "grid-kwise-aliased": Instance("coupled_grid", {"num_agents": 4, "cells": 3, "degree": 2, "horizon": 40,
                                                    "interaction": "kwise"},
                                   state_features="aliased", feature_dim=48, delivery=Delivery("delayed", delay=5),
                                   epsilon=0.3, seed=11),
    "grid-board": Instance("coupled_grid", {"num_agents": 3, "cells": 4, "degree": 1, "horizon": 25,
                                            "layout": "board"},
                           state_features="factored", epsilon=0.2, seed=12),
    "random-small": Instance("random_game", {"num_agents": 2, "values": 8, "num_actions": 3, "coupling": 2},
                             epsilon=0.2, seed=13),
    "random-mid": Instance("random_game", {"num_agents": 3, "values": 6, "num_actions": 2, "coupling": 2,
                                           "horizon": 100},
                           state_features="factored", delivery=Delivery("episodic"), epsilon=0.4, seed=14),
    "random-aliased": Instance("random_game", {"num_agents": 4, "values": 4, "num_actions": 2, "coupling": 3},
                               state_features="aliased", feature_dim=64, epsilon=(0.1, 0.2, 0.4, 0.6), seed=15),
    "partial-meeting": Instance("partial", {"variant": "meeting", "num_agents": 2, "cells": 3, "noise": 0.2},
                                epsilon=0.2, seed=16),
    "partial-tiger": Instance("partial", {"variant": "dec_tiger", "noise": 0.15}, epsilon=0.2, seed=17),
    "partial-boxes": Instance("partial", {"variant": "box_pushing", "length": 4, "noise": 0.1},
                              obs_features="random", obs_dim=8, delivery=Delivery("delayed", delay=3),
                              epsilon=0.3, seed=18),
}


def public_instance(name: str) -> Materialized:
    """Build a named public instance."""
    return materialize(PUBLIC_INSTANCES[name])
