"""Episode generation from an instance's MDP and a behavior policy."""

from __future__ import annotations

import numpy as np

from .mdp import Instance
from .types import Episode


def sample_trajectories(instance: Instance, behavior: np.ndarray, count: int,
                        rng: np.random.Generator) -> list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Generate ``count`` episodes as state indices, without expanding features.

    Draws exactly the same random numbers as ``sample_episodes``.

    Args:
        instance: Instance providing the MDP, gamma, and horizon.
        behavior: ``(S, A)`` behavior policy.
        count: Number of episodes.
        rng: Source of randomness; advanced by the call.

    Returns:
        For each episode, ``(states, actions, rewards, discounts)`` with
        shapes ``(T+1,)``, ``(T,)``, ``(T,)``, ``(T,)``.
    """
    mdp = instance.mdp
    S, A, _ = mdp.successors.shape
    cum_behavior = np.cumsum(behavior, axis=1)
    cum_probs = np.cumsum(mdp.probs, axis=2)
    states = rng.choice(S, size=count, p=mdp.start)
    alive = np.ones(count, dtype=bool)
    lengths = np.zeros(count, dtype=np.int64)
    trace_s, trace_a, trace_r, trace_g = [states.copy()], [], [], []
    for _ in range(instance.horizon):
        u = rng.random(count)
        actions = np.minimum((u[:, None] > cum_behavior[states]).sum(1), A - 1)
        v = rng.random(count)
        k = np.minimum((v[:, None] > cum_probs[states, actions]).sum(1), mdp.probs.shape[2] - 1)
        nxt = mdp.successors[states, actions, k]
        rewards = mdp.reward_mean[states, actions] + mdp.reward_std[states, actions] * rng.standard_normal(count)
        discounts = np.where(mdp.terminal[nxt], 0.0, instance.gamma)
        trace_a.append(actions)
        trace_r.append(rewards)
        trace_g.append(discounts)
        trace_s.append(nxt)
        lengths += alive
        alive &= ~mdp.terminal[nxt]
        states = nxt
        if not alive.any():
            break
    s_mat = np.stack(trace_s, 1)
    a_mat, r_mat, g_mat = (np.stack(x, 1) for x in (trace_a, trace_r, trace_g))
    out = []
    for i in range(count):
        T = int(lengths[i])
        out.append((s_mat[i, : T + 1], a_mat[i, :T].astype(np.int64), r_mat[i, :T], g_mat[i, :T]))
    return out


def sensor_noise(instance: Instance, states: np.ndarray, rng: np.random.Generator) -> np.ndarray | None:
    """The sensor noise of one episode's observations, or ``None`` for a noise-free instance.

    Draws ``(len(states), k)`` Gaussian values with standard deviation σ/√k
    (σ = ``instance.observation_noise``) and zeroes the rows of terminal states. Slot j of every
    action's row at step t gets entry ``[t, j]``. ``sample_episodes`` calls this once per episode,
    in order, after drawing the batch's trajectories.
    """
    sigma = instance.observation_noise
    if sigma <= 0.0:
        return None
    k = instance.features.max_active
    noise = (sigma / np.sqrt(k)) * rng.standard_normal((len(states), k))
    noise[instance.mdp.terminal[states]] = 0.0
    return noise


def sample_episodes(instance: Instance, behavior: np.ndarray, target: np.ndarray | None,
                    count: int, rng: np.random.Generator) -> list[Episode]:
    """Generate ``count`` episodes in parallel.

    Episodes start from the MDP's start distribution, follow ``behavior``,
    and end at a terminal state or after ``instance.horizon`` transitions. A
    truncated episode keeps discount gamma on its last step so learners
    bootstrap from the final state.

    With ``instance.observation_noise`` = σ > 0, each observed nonterminal state's feature slots
    get fresh noise after the trajectories are drawn: one vector ξ ~ N(0, σ²/k I_k) per time step,
    added to slot j of every action's row (the same ξ for all actions of that step), so the
    embedding ψ(s) is observed as ψ(s) + ξ. Terminal rows stay zero.

    Args:
        instance: Instance providing the MDP, features, gamma, and horizon.
        behavior: ``(S, A)`` behavior policy.
        target: ``(S, A)`` target policy to record in episodes, or ``None``
            (control mode).
        count: Number of episodes.
        rng: Source of randomness; advanced by the call.

    Returns:
        ``count`` episodes in generation order.
    """
    episodes = []
    for st, actions, rewards, discounts in sample_trajectories(instance, behavior, count, rng):
        values = instance.features.value[st]
        noise = sensor_noise(instance, st, rng)
        if noise is not None:
            values = values + noise[:, None, :]
        episodes.append(Episode(
            feature_index=instance.features.index[st],
            feature_value=values,
            behavior_probs=behavior[st],
            target_probs=None if target is None else target[st],
            actions=actions,
            rewards=rewards,
            discounts=discounts,
        ))
    return episodes
