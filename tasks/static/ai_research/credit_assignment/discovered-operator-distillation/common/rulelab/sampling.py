"""Episode sampling and step-input construction."""

from __future__ import annotations

import numpy as np

from .mdp import TERMINAL, FiniteMDP
from .types import EpisodeBatch, StepInputs


def _categorical(probs: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """One draw per row of an ``(n, k)`` probability array."""
    cum = np.cumsum(probs, axis=1)
    draws = rng.random(len(probs))[:, None] * cum[:, -1:]
    return np.minimum((draws >= cum).sum(axis=1), probs.shape[1] - 1)


def sample_episodes(mdp: FiniteMDP, behavior: np.ndarray, n: int, rng: np.random.Generator) -> EpisodeBatch:
    """Sample ``n`` episodes from the start distribution under ``behavior``.

    An episode ends at a terminal transition (its last discount is 0) or after
    ``mdp.horizon`` transitions (its last discount stays gamma). Rewards are
    the transition's mean reward plus N(0, noise^2).

    Args:
        mdp: Environment.
        behavior: ``(S, A)`` behavior policy.
        n: Number of episodes.
        rng: Random generator; consumed.

    Returns:
        A right-padded ``EpisodeBatch``.
    """
    H = mdp.horizon
    states = np.full((n, H + 1), TERMINAL, dtype=np.int64)
    actions = np.full((n, H), -1, dtype=np.int64)
    rewards = np.zeros((n, H))
    discounts = np.zeros((n, H))
    lengths = np.zeros(n, dtype=np.int64)
    x = _categorical(np.broadcast_to(mdp.start, (n, mdp.num_states)), rng)
    states[:, 0] = x
    rows = np.arange(n)
    t = 0
    while len(rows) and t < H:
        xs = states[rows, t]
        a = _categorical(behavior[xs], rng)
        k = _categorical(mdp.prob[xs, a], rng)
        nxt = mdp.next_state[xs, a, k]
        r = mdp.reward[xs, a, k]
        if mdp.noise > 0:
            r = r + mdp.noise * rng.standard_normal(len(rows))
        actions[rows, t] = a
        rewards[rows, t] = r
        discounts[rows, t] = np.where(nxt == TERMINAL, 0.0, mdp.gamma)
        states[rows, t + 1] = nxt
        lengths[rows] += 1
        rows = rows[nxt != TERMINAL]
        t += 1
    T = int(lengths.max(initial=0))
    return EpisodeBatch(states[:, : T + 1].copy(), actions[:, :T].copy(), rewards[:, :T].copy(),
                        discounts[:, :T].copy(), lengths)


def step_inputs(batch: EpisodeBatch, Q: np.ndarray, pi: np.ndarray, mu: np.ndarray) -> StepInputs:
    """Turn raw episodes into the step inputs a rule sees, with Q frozen.

    Args:
        batch: Episodes.
        Q: ``(S, A)`` action values; terminal states have value 0.
        pi: ``(S, A)`` target policy (the greedy policy of Q in control).
        mu: ``(S, A)`` behavior policy that generated the episodes.

    Returns:
        ``StepInputs`` with every field 0 on padding and bootstrap values 0
        after a terminal transition.
    """
    S, A = Q.shape
    mask = batch.mask
    T = mask.shape[1]
    x = np.where(mask, batch.states[:, :T], 0)
    a = np.where(mask, batch.actions, 0)
    Qx = Q[x]
    q = np.take_along_axis(Qx, a[..., None], axis=2)[..., 0]
    v = (pi[x] * Qx).sum(axis=2)
    u = (mu[x] * Qx).sum(axis=2)
    m = Qx.max(axis=2)
    pi_a = np.take_along_axis(pi[x], a[..., None], axis=2)[..., 0]
    mu_a = np.take_along_axis(mu[x], a[..., None], axis=2)[..., 0]
    zero = lambda arr: np.where(mask, arr, 0.0)  # noqa: E731
    last = batch.states[np.arange(len(batch.lengths)), batch.lengths]
    alive = last != TERMINAL
    xe = np.where(alive, last, 0)
    Qe = Q[xe]
    return StepInputs(r=zero(batch.rewards), g=zero(batch.discounts), pi=zero(pi_a), mu=zero(mu_a), q=zero(q),
                      v=zero(v), u=zero(u), m=zero(m),
                      v_end=np.where(alive, (pi[xe] * Qe).sum(axis=1), 0.0),
                      u_end=np.where(alive, (mu[xe] * Qe).sum(axis=1), 0.0),
                      m_end=np.where(alive, Qe.max(axis=1), 0.0), mask=mask)
