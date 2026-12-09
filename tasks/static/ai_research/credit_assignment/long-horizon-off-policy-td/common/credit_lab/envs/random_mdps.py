"""Sparse random MDPs with long mixing times."""

from __future__ import annotations

import numpy as np

from ..features import FeatureKind
from ..mdp import Instance
from ._build import Tables, make_features, uniform


def sparse_random(num_states: int, num_actions: int = 3, branching: int = 3, locality: int = 3,
                  reward_density: float = 0.02, noise: float = 0.0, gamma: float = 0.99,
                  epsilon: float = 0.3, feature: FeatureKind = "one_hot", seed: int = 0,
                  horizon: int = 1000, alias_fraction: float = 0.3, policy_classes: int = 0,
                  **feature_options: int) -> Instance:
    """Random sparse MDP on a ring, so information travels slowly.

    Each (s, a) has ``branching`` successors within ``locality`` steps of s
    around the ring, with Dirichlet probabilities. A fraction
    ``reward_density`` of pairs carries a nonzero mean reward drawn from
    N(0, 1). There are no terminal states; episodes start at state 0 and are
    truncated after ``horizon`` steps, after which the learner bootstraps.
    The target policy is a fixed random stochastic policy; exploration is
    uniform. With ``policy_classes`` = m > 0 the target draws only m distinct rows and gives
    each state one of them at random, so the policy does not tell states apart.

    Args:
        num_states: S (150 to 5,000 in the task ranges).
        num_actions: A (3 to 6 in the task ranges).
        branching: Successors per pair.
        locality: Maximum ring distance of a successor.
        reward_density: Fraction of pairs with nonzero mean reward.
        noise: Reward noise standard deviation on every step.
        gamma: Discount factor.
        epsilon: Weight of exploration in the behavior.
        feature: Feature kind; tile coding uses the ring angle.
        seed: Seed for the MDP, policies, and features.
        horizon: Episode length cap.
        alias_fraction: Fraction of merged states for ``"aliased"`` features.
        policy_classes: Number of distinct target rows shared among the states; 0 gives every
            state its own row.
        **feature_options: Passed to the feature builder.

    Returns:
        A validated instance.
    """
    rng = np.random.default_rng(seed)
    S, A, K = num_states, num_actions, branching
    t = Tables(S, A, K)
    shifts = rng.integers(-locality, locality + 1, size=(S, A, K))
    t.successors = (np.arange(S)[:, None, None] + shifts) % S
    t.probs = rng.dirichlet(np.ones(K), size=(S, A))
    rewarded = rng.random((S, A)) < reward_density
    t.reward_mean = np.where(rewarded, rng.standard_normal((S, A)), 0.0)
    t.reward_std[:] = noise
    t.start[0] = 1.0
    mdp = t.freeze()
    if policy_classes > 0:
        target = rng.dirichlet(np.full(A, 0.5), size=policy_classes)[rng.integers(policy_classes, size=S)]
    else:
        target = rng.dirichlet(np.full(A, 0.5), size=S)
    target = 0.98 * target + 0.02 / A
    angle = 2 * np.pi * np.arange(S) / S
    coords = 0.5 + 0.5 * np.stack([np.cos(angle), np.sin(angle)], 1)
    features = make_features(feature, A, mdp.terminal, coords, rng, alias_fraction, **feature_options)
    params = {"num_states": S, "num_actions": A, "branching": K, "locality": locality,
                  "reward_density": reward_density, "noise": noise, "gamma": gamma, "epsilon": epsilon,
                  "feature": feature, "seed": seed, "horizon": horizon,
              **({"policy_classes": policy_classes} if policy_classes > 0 else {})}
    inst = Instance(f"sparse_random-S{S}-A{A}-{feature}-s{seed}", "sparse_random", params, mdp,
                    features, target, uniform(S, A), epsilon, gamma, horizon=horizon)
    inst.validate()
    return inst
