"""Predeclared instance matrix, budgets, and control subset."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from credit_lab import envs
from credit_lab.envs._build import Tables
from credit_lab.features import state_action_features
from credit_lab.mdp import Instance


@dataclass(frozen=True)
class Case:
    key: str
    instance: Instance
    steps: int
    mode: str = "evaluation"
    random_counterexample: bool = False


def hidden_mixture() -> Instance:
    """Aliased persistent modes: non-Markov packets, fully supported actions."""
    tables = Tables(3, 2)
    tables.start[:] = (0.0, 0.2, 0.8)
    tables.set(0, 0, 1)
    tables.set(0, 1, 1)
    tables.set(1, 0, 1, reward=1.0)
    tables.set(1, 1, 0)
    tables.set(2, 0, 2, reward=-1.0)
    tables.set(2, 1, 0)
    mdp = tables.freeze()
    target = np.tile([1.0, 0.0], (3, 1))
    behavior = np.tile([0.2, 0.8], (3, 1))
    feature = state_action_features("aliased", 2, mdp.terminal, np.zeros((3, 1)),
                                    np.random.default_rng(0), alias_groups=np.array([0, 1, 1]))
    instance = Instance("hidden-mixture", "counterexample", {}, mdp, feature,
                        target, behavior, 1.0, 0.99, 50)
    instance.validate()
    return instance


def censored() -> Instance:
    """Full action overlap, but no reward is observable before the time limit."""
    tables = Tables(3, 2)
    tables.start[0] = 1.0
    tables.terminal[2] = True
    tables.set(0, slice(None), 1)
    tables.set(1, slice(None), 2, reward=1.0)
    mdp = tables.freeze()
    policy = np.full((3, 2), 0.5)
    features = state_action_features("one_hot", 2, mdp.terminal, np.zeros((3, 1)),
                                     np.random.default_rng(0))
    instance = Instance("censored-tabular", "counterexample", {}, mdp, features,
                        policy, policy, 0.6, 0.99, 1)
    instance.validate()
    return instance


def cases() -> list[Case]:
    public = envs.public_instances()
    keys = ["key_tab", "key_tile", "key_alias", "umb_tab", "umb_rand", "chain_tab",
            "chain_tile", "sparse_tab", "sparse_tile", "key_alias_exo", "umb_tile_exo", "sparse_rand_noise",
            "baird", "two_state", "kolter", "rnd0"]
    budgets = [200_000, 64_000, 64_000, 200_000, 64_000, 200_000, 64_000, 200_000,
               64_000, 64_000, 64_000, 64_000, 60_000, 60_000, 60_000, 60_000]
    result = [Case(key, instance, budget, random_counterexample=key == "rnd0")
              for key, instance, budget in zip(keys, public, budgets, strict=True)]
    # keys follow public_instances() by position: check the pairing by family and features
    expected = {"key_alias_exo": ("key_door", "exogenous"), "umb_tile_exo": ("umbrella", "exogenous"),
                "sparse_rand_noise": ("sparse_random", "noise"),
                "baird": ("counterexample", "baird"), "two_state": ("counterexample", "two_state"),
                "kolter": ("counterexample", "kolter"), "rnd0": ("counterexample", "random")}
    for case in result:
        if case.key in expected:
            family, word = expected[case.key]
            assert case.instance.family == family and word in case.instance.name, (case.key, case.instance.name)
    result += [
        Case("key_tab150", envs.key_door(150, 4, 0, 0.995, 0.6, "one_hot", seed=41), 200_000),
        Case("chain_tab50", envs.discount_chain(4, 50, 0, 0.99, 0.6, "one_hot", seed=42), 200_000),
        Case("chain_tab30k", envs.discount_chain(8, 930, 0, 0.999, 0.6, "one_hot", seed=43), 96_000),
        Case("key_rand", envs.key_door(100, 4, 0.4, 0.995, 0.3, "random", seed=44), 48_000),
        Case("key_rand_long", envs.key_door(700, 4, 0.4, 0.995, 0.3, "random", seed=44), 48_000),
        Case("key_rand_off", envs.key_door(100, 4, 0.4, 0.995, 0.6, "random", seed=44), 48_000),
        Case("key_rand_noise", envs.key_door(100, 4, 1.0, 0.995, 0.3, "random", seed=44), 48_000),
        Case("key_alias_low", envs.key_door(100, 3, 0.2, 0.99, 0.3, "aliased", seed=2,
                                           alias_fraction=0.05), 64_000),
        Case("key_alias_high", envs.key_door(100, 3, 0.2, 0.99, 0.3, "aliased", seed=2,
                                            alias_fraction=0.70), 64_000),
        Case("umb_tile", envs.umbrella(140, 3, 1.0, 0.995, 0.6, "tile", seed=45), 48_000),
        Case("umb_alias", envs.umbrella(140, 3, 1.0, 0.995, 0.6, "aliased", seed=45), 48_000),
        Case("chain_rand", envs.discount_chain(5, 175, 0.35, 0.995, 0.6, "random", seed=46), 48_000),
        Case("chain_alias", envs.discount_chain(5, 175, 0.35, 0.995, 0.6, "aliased", seed=46), 48_000),
        Case("sparse_rand", envs.sparse_random(400, 4, gamma=0.995, epsilon=0.6, feature="random",
                                              seed=47, horizon=1000), 48_000),
        Case("sparse_alias", envs.sparse_random(400, 4, gamma=0.995, epsilon=0.6, feature="aliased",
                                               seed=47, horizon=1000), 48_000),
        Case("rnd7", envs.random_counterexample(7, 0.997), 60_000, random_counterexample=True),
        Case("rnd23", envs.random_counterexample(23, 0.995), 60_000, random_counterexample=True),
        Case("rare_exit", envs.two_state(0.999, leave=0.001), 60_000),
        Case("hidden_mix", hidden_mixture(), 60_000),
        Case("censored", censored(), 60_000),
    ]
    # sensor noise: the same sparse random instance without noise and at three noise levels
    quiet = envs.sparse_random(600, 4, gamma=0.99, epsilon=0.4, feature="random", random_dim=32, policy_classes=4,
                               seed=48, horizon=500)
    result.append(Case("sparse_rand_quiet", quiet, 64_000))
    for sigma in (0.1, 0.3, 0.6):
        result.append(Case(f"sparse_rand_noise{round(sigma * 10)}", envs.with_sensor_noise(quiet, sigma), 64_000))
    # the size of an exogenous process, around the public key_door aliased instance with a chain
    key_alias = next(case.instance for case in result if case.key == "key_alias")
    for states in (8, 64):
        result.append(Case(f"key_alias_exo{states}", envs.with_exogenous(key_alias, num_states=states, seed=7),
                           64_000))
    result.append(Case("chain_alias_exo", envs.with_exogenous(
        next(case.instance for case in result if case.key == "chain_alias"), num_states=32, active=2,
        stay=0.9, seed=48), 48_000))
    for key in ("key_tab", "key_tile", "umb_tab", "chain_tab", "chain_tile", "sparse_tab", "umb_tile"):
        instance = next(case.instance for case in result if case.key == key)
        result.append(Case(key, instance, 64_000, "control"))
    return result
