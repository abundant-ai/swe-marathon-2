"""Delayed-reward families: key_door, umbrella, and discount_chain."""

from __future__ import annotations

import numpy as np

from ..features import FeatureKind
from ..mdp import Instance
from ._build import Tables, distractor_explore, make_features, uniform


def key_door(length: int, n_distractors: int = 2, noise: float = 0.0, gamma: float = 0.99,
             epsilon: float = 0.3, feature: FeatureKind = "one_hot", seed: int = 0,
             key_cost: float = 0.1, distractor_bias: float = 0.8, alias_fraction: float = 0.3,
             target_spread: float = 0.2, **feature_options: int) -> Instance:
    """A key picked up at the start pays off only at the end of a long corridor.

    Layout: state 0 is the key room. Action 0 takes the key at a cost
    ``key_cost``; every other action enters the corridor without it. The
    corridor has ``length`` positions, each with and without the key. Action 0
    and every distractor action (2 and up) move forward, action 1 stays. Leaving
    the last position reaches the door: reward 1 with the key, 0 without, then
    termination. Corridor steps carry zero-mean reward noise.

    In the corridor, the target policy mixes (action 0 with probability 0.95,
    stay with 0.05) with the uniform policy, giving the uniform part weight
    ``target_spread``. Distractor actions are equivalent to action 0, but the
    target rarely uses them, so their importance ratio is below one (zero when
    ``target_spread`` is 0). In the key room it takes the key with
    probability 0.9.

    Args:
        length: Corridor length (20 to 2,000 in the task ranges).
        n_distractors: Number of distractor actions (2 to 6 in the task ranges).
        noise: Reward noise standard deviation on corridor steps.
        gamma: Discount factor.
        epsilon: Weight of the exploration policy in the behavior.
        feature: Feature kind. ``"aliased"`` merges the with-key and
            without-key states at a random ``alias_fraction`` of positions.
        seed: Seed for features and aliasing.
        key_cost: Immediate reward cost of taking the key.
        distractor_bias: Share of exploration mass on distractor actions.
        alias_fraction: Fraction of aliased positions.
        target_spread: Weight of the uniform policy in the corridor target.
        **feature_options: Passed to the feature builder.

    Returns:
        A validated instance.
    """
    rng = np.random.default_rng(seed)
    A = 2 + n_distractors
    S = 2 + 2 * length
    door = S - 1
    t = Tables(S, A)
    t.start[0] = 1.0
    t.terminal[door] = True
    pos = np.arange(1, length + 1)
    idx = lambda p, k: 1 + 2 * (p - 1) + k
    t.set(0, 0, idx(1, 1), reward=-key_cost)
    for a in range(1, A):
        t.set(0, a, idx(1, 0))
    movers = [0] + list(range(2, A))
    for key in (0, 1):
        here = idx(pos, key)
        nxt = np.where(pos < length, idx(np.minimum(pos + 1, length), key), door)
        for a in movers:
            t.set(here, a, nxt, reward=0.0, noise=noise)
        t.set(here, 1, here, reward=0.0, noise=noise)
        t.reward_mean[idx(length, key), movers] = float(key)
    mdp = t.freeze()
    target = np.zeros((S, A))
    target[0, 0], target[0, 1] = 0.9, 0.1
    target[1:, 0], target[1:, 1] = 0.95, 0.05
    target[1:] = (1.0 - target_spread) * target[1:] + target_spread / A
    target[door] = uniform(1, A)
    explore = distractor_explore(S, A, np.arange(2, A), distractor_bias)
    coords = np.zeros((S, 2))
    coords[1:door, 0] = np.repeat(pos / length, 2)
    coords[1:door, 1] = np.tile([0.0, 1.0], length)
    coords[0] = (0.0, 0.5)
    groups = np.arange(S)
    aliased_pos = pos[rng.random(length) < alias_fraction]
    groups[idx(aliased_pos, 1)] = idx(aliased_pos, 0)
    features = make_features(feature, A, mdp.terminal, coords, rng, alias_fraction,
                             alias_groups=groups if feature == "aliased" else None,
                             **feature_options)
    params = {"length": length, "n_distractors": n_distractors, "noise": noise, "gamma": gamma,
                  "epsilon": epsilon, "feature": feature, "seed": seed, "key_cost": key_cost,
                  "target_spread": target_spread}
    inst = Instance(f"key_door-L{length}-D{n_distractors}-{feature}-s{seed}", "key_door", params,
                    mdp, features, target, explore, epsilon, gamma, horizon=4 * length + 50)
    inst.validate()
    return inst


def umbrella(length: int, n_distractors: int = 2, noise: float = 1.0, gamma: float = 0.99,
             epsilon: float = 0.3, feature: FeatureKind = "one_hot", seed: int = 0,
             distractor_bias: float = 0.8, alias_fraction: float = 0.3,
             target_spread: float = 0.2, **feature_options: int) -> Instance:
    """The first action decides the final reward; every reward in between is noise.

    The weather (rain or sun) is drawn at the start and visible there. Action 0
    takes the umbrella, any other action does not. Then ``length`` chain steps
    follow; every action moves forward. At the end the reward is +1 if the
    umbrella matches the weather and -1 otherwise. Chain steps carry zero-mean
    noise. The target policy picks the matching choice with probability 0.9.
    Along the chain it mixes (action 0 with 0.9, action 1 with 0.1) with the
    uniform policy, giving the uniform part weight ``target_spread``.

    Args:
        length: Chain length (40 to 1,000 in the task ranges).
        n_distractors: Distractor actions (2 to 4 in the task ranges); in the chain they act like
            every other action.
        noise: Reward noise standard deviation on chain steps (0 to 2).
        gamma: Discount factor.
        epsilon: Weight of exploration in the behavior.
        feature: Feature kind.
        seed: Seed for features.
        distractor_bias: Share of exploration mass on distractor actions.
        alias_fraction: Fraction of merged states for ``"aliased"`` features.
        target_spread: Weight of the uniform policy along the chain target.
        **feature_options: Passed to the feature builder.

    Returns:
        A validated instance.
    """
    rng = np.random.default_rng(seed)
    A = 2 + n_distractors
    S = 2 + 4 * length + 1
    end = S - 1
    t = Tables(S, A)
    t.start[0] = t.start[1] = 0.5
    t.terminal[end] = True
    idx = lambda p, w, u: 2 + 4 * (p - 1) + 2 * w + u
    for w in (0, 1):
        t.set(w, 0, idx(1, w, 1))
        for a in range(1, A):
            t.set(w, a, idx(1, w, 0))
    pos = np.arange(1, length + 1)
    for w in (0, 1):
        for u in (0, 1):
            here = idx(pos, w, u)
            nxt = np.where(pos < length, idx(np.minimum(pos + 1, length), w, u), end)
            t.set(here, slice(None), nxt[:, None], reward=0.0, noise=noise)
            t.reward_mean[idx(length, w, u), :] = 1.0 if u == w else -1.0
    mdp = t.freeze()
    target = np.zeros((S, A))
    target[0, 1:] = 0.9 / (A - 1)
    target[0, 0] = 0.1
    target[1, 0], target[1, 1:] = 0.9, 0.1 / (A - 1)
    target[2:, 0], target[2:, 1] = 0.9, 0.1
    target[2:] = (1.0 - target_spread) * target[2:] + target_spread / A
    target[end] = uniform(1, A)
    explore = distractor_explore(S, A, np.arange(2, A), distractor_bias)
    coords = np.zeros((S, 3))
    coords[:2, 1] = (0.0, 1.0)
    for w in (0, 1):
        for u in (0, 1):
            coords[idx(pos, w, u)] = np.stack([pos / length, np.full(length, w), np.full(length, u)], 1)
    features = make_features(feature, A, mdp.terminal, coords, rng, alias_fraction, **feature_options)
    params = {"length": length, "n_distractors": n_distractors, "noise": noise, "gamma": gamma,
                  "epsilon": epsilon, "feature": feature, "seed": seed, "target_spread": target_spread}
    inst = Instance(f"umbrella-L{length}-D{n_distractors}-{feature}-s{seed}", "umbrella", params,
                    mdp, features, target, explore, epsilon, gamma, horizon=length + 5)
    inst.validate()
    return inst


def discount_chain(n_chains: int, max_delay: int, noise: float = 0.0, gamma: float = 0.99,
                   epsilon: float = 0.3, feature: FeatureKind = "one_hot", seed: int = 0,
                   alias_fraction: float = 0.3, **feature_options: int) -> Instance:
    """Several chains with different delays pay off; one is best.

    At the start, action c enters chain c. Delays are spread evenly from 1 to
    ``max_delay`` and rewards are drawn near 1, so which chain is best depends
    on gamma. Every action moves along a chain. The target policy at the start
    is a fixed random distribution; along chains it uses action 0 (0.9) or the
    other actions.

    Args:
        n_chains: Number of chains and of actions (2 to 8).
        max_delay: Longest chain (30 to 1,000 in the task ranges).
        noise: Reward noise on chain steps.
        gamma: Discount factor.
        epsilon: Weight of exploration (uniform) in the behavior.
        feature: Feature kind.
        seed: Seed for rewards, the start policy, and features.
        alias_fraction: Fraction of merged states for ``"aliased"`` features.
        **feature_options: Passed to the feature builder.

    Returns:
        A validated instance.
    """
    rng = np.random.default_rng(seed)
    A = n_chains
    delays = np.unique(np.linspace(1, max_delay, n_chains).round().astype(int))
    delays = np.resize(delays, n_chains)
    rewards = 1.0 + rng.uniform(-0.1, 0.1, n_chains)
    offsets = np.concatenate([[1], 1 + np.cumsum(delays)])
    S = int(offsets[-1]) + 1
    end = S - 1
    t = Tables(S, A)
    t.start[0] = 1.0
    t.terminal[end] = True
    coords = np.zeros((S, 2))
    for c in range(n_chains):
        first = int(offsets[c])
        t.set(0, c, first)
        here = first + np.arange(delays[c])
        nxt = np.where(here < first + delays[c] - 1, here + 1, end)
        t.set(here, slice(None), nxt[:, None], reward=0.0, noise=noise)
        t.reward_mean[first + delays[c] - 1, :] = rewards[c]
        coords[here] = np.stack([(np.arange(delays[c]) + 1) / max_delay, np.full(delays[c], c / max(n_chains - 1, 1))], 1)
    mdp = t.freeze()
    target = np.zeros((S, A))
    target[0] = rng.dirichlet(np.ones(A))
    target[1:, 0] = 0.9
    target[1:, 1:] = 0.1 / (A - 1)
    target[end] = uniform(1, A)
    explore = uniform(S, A)
    features = make_features(feature, A, mdp.terminal, coords, rng, alias_fraction, **feature_options)
    params = {"n_chains": n_chains, "max_delay": max_delay, "noise": noise, "gamma": gamma,
                  "epsilon": epsilon, "feature": feature, "seed": seed}
    inst = Instance(f"discount_chain-C{n_chains}-D{max_delay}-{feature}-s{seed}", "discount_chain",
                    params, mdp, features, target, explore, epsilon, gamma,
                    horizon=int(delays.max()) + 5)
    inst.validate()
    return inst
