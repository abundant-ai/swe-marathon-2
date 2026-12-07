"""Decentralized policy improvement on the empirical model.

Two steps, both on the model's visited pairs:

1. Joint value iteration, V*(x) = max_{p at x} (r_p + G_p V*). Each agent
   takes its component of the best joint action at the state behind its
   observation. When agents observe the state, this is an optimal joint
   policy of the model executed by independent agents.
2. Natural policy gradient on per-agent softmax tables θ_i[o, a], started
   from step 1. Agent i's step at observation o is the d^π-weighted mean of
   its marginal advantage Ā_i(x, a) = E_{b_{−i} ~ π_{−i}}[Q(x, (a, b_{−i}))] − V(x)
   over the states x behind o. This is the exact policy gradient of the
   model's team return for reactive policies (scaled per observation), so it
   can only help where observations alias states.

The better of the two policies on the model's start distribution is kept.
"""

from __future__ import annotations

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import spsolve

from team_credit.model import Model, pair_probs
from team_credit.planning import solve_values

GREEDY_LOGIT = 8.0
NPG_STEPS = 10
NPG_STEP_SIZE = 2.0
VI_TOLERANCE = 1e-9
VI_ITERATIONS = 5000


def softmax(logits: np.ndarray) -> np.ndarray:
    """Softmax over the last axis."""
    z = logits - logits.max(axis=-1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=-1, keepdims=True)


def joint_greedy(model: Model) -> np.ndarray:
    """Pair id of the best visited joint action at each state (−1 where none was visited)."""
    X = model.num_states
    V = np.zeros(X)
    order = model.pair_state
    best = np.full(X, -1, dtype=np.int64)
    for _ in range(VI_ITERATIONS):
        q = model.rewards + model.next_weights @ V
        new = np.full(X, -np.inf)
        np.maximum.at(new, order, q)
        new[~np.isfinite(new)] = 0.0
        done = np.max(np.abs(new - V)) <= VI_TOLERANCE * max(1.0, np.max(np.abs(new)))
        V = new
        if done:
            break
    q = model.rewards + model.next_weights @ V
    for x in range(X):
        lo, hi = model.indptr[x], model.indptr[x + 1]
        if hi > lo:
            best[x] = lo + int(np.argmax(q[lo:hi]))
    return best


def state_probs(logits: list[np.ndarray], state_obs: np.ndarray) -> np.ndarray:
    """``(X, N, A)`` policy at every state from per-agent tables ``θ_i (O_i, A)``."""
    return np.stack([softmax(logits[i][state_obs[:, i]]) for i in range(len(logits))], axis=1)


def restricted_values(model: Model, probs: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """V on the model with the policy renormalized over visited joint actions.

    Returns:
        ``(V (X,), Q at pairs (P,), normalized pair weights (P,))``.
    """
    X = model.num_states
    raw = pair_probs(model, probs)
    covered = np.bincount(model.pair_state, weights=raw, minlength=X)
    norm = raw / np.maximum(covered[model.pair_state], 1e-300)
    V = solve_values(model, norm, np.zeros(X))
    return V, model.rewards + model.next_weights @ V, norm


def visitation(model: Model, norm: np.ndarray) -> np.ndarray:
    """Discounted state visitation from the empirical start distribution: (I − (W G)ᵀ) d = ρ."""
    X = model.num_states
    W = sp.csr_matrix((norm, (model.pair_state, np.arange(len(norm)))), shape=(X, len(norm)))
    system = (sp.identity(X, format="csr") - (W @ model.next_weights).T).tocsc()
    return np.maximum(np.atleast_1d(spsolve(system, model.start)), 0.0)


def improve(model: Model, state_obs: np.ndarray, num_obs: list[int], num_actions: int) -> list[np.ndarray]:
    """New per-agent logit tables from the model.

    Args:
        model: The empirical model.
        state_obs: ``(X, N)`` each agent's observation id at each state.
        num_obs: Number of observation ids of each agent.
        num_actions: A.

    Returns:
        One ``(O_i, A)`` table per agent.
    """
    N = len(num_obs)
    X = model.num_states
    best = joint_greedy(model)
    has = best >= 0
    logits = [np.zeros((num_obs[i], num_actions)) for i in range(N)]
    for i in range(N):
        np.add.at(logits[i], (state_obs[has, i], model.pair_actions[best[has], i]), model.visits[has])
        scale = logits[i].max(axis=1, keepdims=True)
        logits[i] = GREEDY_LOGIT * logits[i] / np.where(scale > 0, scale, 1.0)
    candidates = [[t.copy() for t in logits]]
    for _ in range(NPG_STEPS):
        probs = state_probs(logits, state_obs)
        V, q, norm = restricted_values(model, probs)
        d = visitation(model, norm)
        for i in range(N):
            num = np.zeros((X, num_actions))
            den = np.zeros((X, num_actions))
            np.add.at(num, (model.pair_state, model.pair_actions[:, i]), norm * q)
            np.add.at(den, (model.pair_state, model.pair_actions[:, i]), norm)
            marginal = np.where(den > 0, num / np.maximum(den, 1e-300), V[:, None])
            adv = (marginal - V[:, None]) * d[:, None]
            step = np.zeros((num_obs[i], num_actions))
            mass = np.zeros(num_obs[i])
            np.add.at(step, state_obs[:, i], adv)
            np.add.at(mass, state_obs[:, i], d)
            step /= np.maximum(mass, 1e-300)[:, None]
            scale = np.max(np.abs(step))
            if scale > 0:
                logits[i] = logits[i] + NPG_STEP_SIZE * step / scale
        candidates.append([t.copy() for t in logits])
    returns = []
    for cand in candidates:
        V, _, _ = restricted_values(model, state_probs(cand, state_obs))
        returns.append(float(model.start @ V))
    return candidates[int(np.argmax(returns))]
