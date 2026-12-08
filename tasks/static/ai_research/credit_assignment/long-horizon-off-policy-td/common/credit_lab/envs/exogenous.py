"""Exogenous distractors: observations that carry a process the agent cannot influence.

``with_exogenous`` turns an instance into its product with an independent Markov chain. The chain
ignores the actions, never affects rewards or policies, and starts at its stationary distribution.
Each chain state switches on a few features of its own in every action's block, with the value the
instance's own features most often take, and all feature indices are shuffled by one permutation,
so the distractor features are not a separate block. Q^pi of the product depends
on the original state only.
"""

from __future__ import annotations

import dataclasses

import numpy as np

from ..mdp import FeatureMap, FiniteMDP, Instance

__all__ = ["with_exogenous"]


def _chain(num_states: int, stay: float, fanout: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """A sticky random chain: stay with probability ``stay``, else move to one of ``fanout`` others."""
    succ = np.zeros((num_states, fanout + 1), dtype=np.int64)
    prob = np.zeros((num_states, fanout + 1))
    for e in range(num_states):
        others = rng.choice(np.delete(np.arange(num_states), e), size=fanout, replace=False)
        succ[e] = np.concatenate([[e], others])
        prob[e] = np.concatenate([[stay], np.full(fanout, (1.0 - stay) / fanout)])
    return succ, prob


def _stationary(succ: np.ndarray, prob: np.ndarray) -> np.ndarray:
    n = succ.shape[0]
    P = np.zeros((n, n))
    np.add.at(P, (np.repeat(np.arange(n), succ.shape[1]), succ.reshape(-1)), prob.reshape(-1))
    x = np.full(n, 1.0 / n)
    for _ in range(100_000):
        nxt = x @ P
        if np.abs(nxt - x).sum() < 1e-14:
            break
        x = nxt
    return x / x.sum()


def with_exogenous(instance: Instance, num_states: int = 32, active: int = 2, stay: float = 0.9,
                   fanout: int = 3, pool: int | None = None, seed: int = 0) -> Instance:
    """The product of an instance with an independent, action-free distractor chain.

    State ``(s, e)`` has index ``s * num_states + e``. The original state ``s`` moves as before;
    the chain state ``e`` moves on its own. Rewards, the target policy and the exploration
    policy depend on ``s`` only. A terminal ``s`` makes ``(s, e)`` terminal for every ``e``.

    Args:
        instance: The instance to extend.
        num_states: Number of chain states E (at least ``fanout + 1``).
        active: Features each chain state switches on in each action's row. Every action has its
            own indices, as the instance's features do, and they take the instance's most
            common nonzero feature magnitude as their value.
        stay: Probability that the chain keeps its state for a step.
        fanout: Number of other states the chain can move to from each state.
        pool: Number of distractor feature indices per action that the chain states draw from;
            default ``max(4 * num_states, 64)``.
        seed: Source of the chain, its features, and the index permutation.

    Returns:
        A validated instance with ``num_states`` times as many states and ``A * pool`` more features.
    """
    if num_states < fanout + 1 or not 0.0 <= stay < 1.0 or active < 1:
        raise ValueError("need num_states > fanout, 0 <= stay < 1 and active >= 1")
    rng = np.random.default_rng(seed)
    mdp, feats = instance.mdp, instance.features
    S, A, K = mdp.successors.shape
    E = num_states
    chain_succ, chain_prob = _chain(E, stay, fanout, rng)
    F = chain_succ.shape[1]
    succ = mdp.successors[:, None, :, :, None] * E + chain_succ[None, :, None, None, :]
    prob = mdp.probs[:, None, :, :, None] * chain_prob[None, :, None, None, :]
    terminal = np.repeat(mdp.terminal, E)
    start = (mdp.start[:, None] * _stationary(chain_succ, chain_prob)[None, :]).reshape(-1)
    product = FiniteMDP(successors=succ.reshape(S * E, A, K * F), probs=prob.reshape(S * E, A, K * F),
                        reward_mean=np.repeat(mdp.reward_mean, E, axis=0),
                        reward_std=np.repeat(mdp.reward_std, E, axis=0), terminal=terminal, start=start)
    pool = pool or max(4 * E, 64)
    if active > pool:
        raise ValueError("active must not exceed pool")
    chain_index = np.stack([rng.choice(pool, size=active, replace=False) for _ in range(E)])
    dim = feats.dim + A * pool
    perm = rng.permutation(dim)
    k = feats.max_active
    magnitudes, counts = np.unique(np.round(np.abs(feats.value[feats.value != 0]), 12), return_counts=True)
    typical = float(magnitudes[np.argmax(counts)]) if magnitudes.size else 1.0
    index = np.zeros((S, E, A, k + active), dtype=np.int64)
    value = np.zeros((S, E, A, k + active))
    index[..., :k] = feats.index[:, None]
    value[..., :k] = feats.value[:, None]
    index[..., k:] = (feats.dim + np.arange(A)[None, :, None] * pool + chain_index[:, None, :])[None]
    value[..., k:] = typical
    index = perm[index]
    # each row lists its entries by index, zero entries last, so a slot's position says nothing
    order = np.argsort(np.where(value != 0.0, index, dim), axis=-1, kind="stable")
    index = np.take_along_axis(index, order, axis=-1)
    value = np.take_along_axis(value, order, axis=-1)
    dead = terminal.reshape(S, E)
    index[dead] = 0
    value[dead] = 0.0
    features = FeatureMap(index=index.reshape(S * E, A, k + active).astype(np.int32),
                          value=value.reshape(S * E, A, k + active), dim=int(dim), kind=feats.kind)
    out = dataclasses.replace(
        instance, name=f"{instance.name}+exogenous{E}",
        params={**instance.params, "exogenous": {"num_states": E, "active": active, "stay": stay,
                                                  "fanout": fanout, "pool": pool, "seed": seed}},
        mdp=product, features=features,
        target=np.repeat(instance.target, E, axis=0), explore=np.repeat(instance.explore, E, axis=0))
    out.validate()
    return out
