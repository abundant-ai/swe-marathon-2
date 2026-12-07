"""Instances, budgets, hyperparameter grids, and seeds for the comparison."""

from dataclasses import dataclass, replace

import numpy as np

from credit_lab import envs
from credit_lab.mdp import FeatureMap, Instance
from credit_lab.references import REFERENCES


SELECTION_SEED = 101
TEST_SEEDS = (11, 23, 37)


@dataclass(frozen=True)
class Case:
    name: str
    instance: Instance
    budget: int
    group: str = "public"
    mode: str = "evaluation"
    restricted_lstd: bool = False
    ablate: bool = False


def hidden_two_state():
    """A censored, aliased variant of the two-state counterexample."""
    instance = envs.two_state(leave=0.0, horizon=2, reward=0.0)
    mean = instance.mdp.reward_mean.copy()
    mean[1, 0] = 1.0
    mdp = replace(instance.mdp, reward_mean=mean)
    index = np.tile(np.arange(2, dtype=np.int32)[None, :, None], (3, 1, 1))
    value = np.ones((3, 2, 1))
    value[-1] = 0.0
    result = replace(instance, name="hidden_two_state", mdp=mdp,
                     features=FeatureMap(index, value, 2, "aliased"))
    result.validate()
    return result


def cases():
    public = envs.public_instances()
    public_names = ("key50", "key-tile", "key-alias", "umbrella50", "umbrella-random", "chain60",
                    "chain-tile", "random200", "random-tile", "baird", "two-state", "kolter", "ce0")
    public_budgets = (200000, 80000, 80000, 200000, 80000, 200000, 80000, 200000, 80000,
                      60000, 60000, 60000, 60000)
    result = {
        name: Case(name, instance, budget, restricted_lstd=name == "ce0",
                   ablate=name in {"key50", "key-tile", "umbrella50", "baird"})
        for name, instance, budget in zip(public_names, public, public_budgets)
    }

    def add(name, instance, budget, group="stress", **kwargs):
        result[name] = Case(name, instance, budget, group, **kwargs)

    add("key150", envs.key_door(150, 6, gamma=0.995, epsilon=0.6, target_spread=0.05), 200000)
    add("chain50", envs.discount_chain(8, 50, gamma=0.995, epsilon=0.6, seed=12), 200000)
    add("random5000", envs.sparse_random(5000, 6, gamma=0.999, epsilon=0.6, seed=14), 80000)
    add("ce11", envs.random_counterexample(11), 60000, restricted_lstd=True)
    add("ce25", envs.random_counterexample(25, gamma=0.999), 60000, restricted_lstd=True)
    add("baird-small-scale", envs.baird(8, gamma=0.999, scale=0.005), 60000)
    add("two-state-rare", envs.two_state(gamma=0.999, leave=0.001), 60000)
    add("ce-alias", hidden_two_state(), 60000)

    common = dict(length=250, n_distractors=4, gamma=0.999, epsilon=0.2, feature="aliased",
                  alias_fraction=0.0, target_spread=0.05, seed=71)
    for knob, overrides in (
        ("base", {}), ("delay", {"length": 1000}), ("off", {"epsilon": 0.6}),
        ("noise", {"noise": 1.0}), ("alias", {"alias_fraction": 0.7}),
        ("joint", {"length": 2000, "epsilon": 0.6, "noise": 1.0, "alias_fraction": 0.7}),
    ):
        add(f"axis-{knob}", envs.key_door(**(common | overrides)), 80000, "axes",
            ablate=knob in {"noise", "joint"})

    add("key-random", envs.key_door(320, 4, 0.4, 0.998, 0.6, "random", seed=27), 60000, "matrix")
    add("umbrella-tile", envs.umbrella(260, 4, 1.0, 0.998, 0.6, "tile", seed=28), 60000, "matrix")
    add("umbrella-alias", envs.umbrella(260, 4, 1.0, 0.998, 0.6, "aliased", seed=29), 60000, "matrix")
    add("chain-random", envs.discount_chain(6, 250, 0.2, 0.998, 0.6, "random", seed=30), 60000, "matrix")
    add("chain-alias", envs.discount_chain(6, 250, 0.2, 0.998, 0.6, "aliased", seed=33), 60000, "matrix")
    add("random-random", envs.sparse_random(400, 4, gamma=0.995, epsilon=0.6, feature="random", seed=34),
        60000, "matrix")
    add("random-alias", envs.sparse_random(400, 4, gamma=0.995, epsilon=0.6, feature="aliased", seed=35),
        60000, "matrix")

    for label in ("key50", "key-tile", "umbrella50", "umbrella-tile", "chain60", "chain-tile", "random200",
                  "random-tile"):
        add(f"ctl-{label}", result[label].instance, 60000, "control", mode="control")
    return result


def grid(instance):
    """Unmodified credit_lab settings; adjust non-default steps for feature scale."""
    square_norms = np.asarray(instance.features.dense().power(2).sum(axis=1)).ravel()
    scale = max(float(np.mean(square_norms[square_norms > 0])), 1e-12)
    grid = {name: [{}] for name in REFERENCES}
    for name in ("q_lambda", "tree_backup", "retrace", "rbis", "truncated_is"):
        grid[name] += [dict(alpha=alpha / scale, lam=trace) for alpha, trace in
                       ((0.006, 0.0), (0.04, 0.5), (0.2, 0.99), (0.03, 1.0), (0.5, 0.95))]
    grid["gq"] += [dict(alpha=alpha / scale, beta=beta / scale, lam=trace)
                   for alpha, beta, trace in ((0.005, 0.025, 0.0), (0.02, 0.05, 0.5),
                       (0.02, 0.02, 0.9), (0.001, 0.01, 0.99), (0.2, 0.04, 0.0))]
    grid["emphatic"] += [dict(alpha=alpha / scale, lam=trace, max_followon=cap)
                         for alpha, trace, cap in ((0.0003, 0.0, 1000), (0.003, 0.5, 100),
                             (0.02, 0.9, 10), (0.05, 0.99, 3), (0.003, 0.95, 30))]
    grid["lstd"] += [dict(lam=0.9), dict(lam=0.0), dict(lam=0.99), dict(lam=0.9, retrace=True),
                     dict(lam=0.5, ridge=1e-12), dict(lam=0.5, ridge=1e-4)]
    grid["target_network"] += [dict(alpha=alpha, lam=trace, epochs=epochs, sync_every=sync)
                               for alpha, trace, epochs, sync in ((0.1, 0.0, 5, 1),
                                   (0.2, 0.9, 5, 2), (0.5, 0.99, 5, 1),
                                   (0.9, 0.95, 3, 1), (0.2, 1.0, 10, 4))]
    return grid
