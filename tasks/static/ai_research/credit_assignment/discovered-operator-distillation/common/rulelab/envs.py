"""The training environment families.

Each builder returns an ``Instance``: an MDP, a target policy, and the
exploration distribution that the behavior policy mixes in with weight
``epsilon``. ``favor`` in [0, 1] skews that distribution toward one action
(usually one the target policy uses little): 0 is uniform, 1 puts all the
exploration mass on that action.

| Family | Parameters |
| --- | --- |
| ``key_door`` | length 10-1000, n_distractors 1-6, noise 0-1 |
| ``umbrella`` | length 10-1000, noise 0-2 |
| ``discount_chain`` | n_chains 2-8, delay 1-1000 |
| ``distractor_corridor`` | length 10-1000, n_actions 2-8 |
| ``sparse_random`` | num_states 20-1000, num_actions 2-6 |

All families take ``gamma`` (0.9-0.999), ``epsilon`` (0.05-0.6), ``favor``
and ``seed``. Every instance has at most 2,000 states.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from .mdp import TERMINAL, FiniteMDP, Instance


def _base(rng: np.random.Generator, S: int, A: int, favor: float, favored: np.ndarray) -> np.ndarray:
    """Exploration distribution: uniform mixed with a point mass on ``favored[s]`` in each state."""
    base = np.full((S, A), (1.0 - favor) / A)
    base[np.arange(S), favored] += favor
    return base


def _chain_tables(S: int, A: int, K: int = 1) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Empty successor, probability and reward tables with every slot terminal."""
    nxt = np.full((S, A, K), TERMINAL, dtype=np.int64)
    prob = np.zeros((S, A, K))
    prob[:, :, 0] = 1.0
    return nxt, prob, np.zeros((S, A, K))


def _start(S: int, s0: int = 0) -> np.ndarray:
    start = np.zeros(S)
    start[s0] = 1.0
    return start


def key_door(length: int, n_distractors: int, noise: float = 0.0, gamma: float = 0.99, epsilon: float = 0.3,
             favor: float = 0.5, seed: int = 0) -> Instance:
    """A key taken at the start of a corridor pays off only at the door.

    States: the start (position 0) and positions 1 .. length-1, each with and
    without the key, so 2 * length - 1 states. Action 0 at the start takes the
    key at a cost of 0.05; any other action skips it. In the corridor action 0
    moves forward and the ``n_distractors`` other actions do exactly the same.
    Leaving the last position ends the episode with reward 1 with the key and
    0 without. Every reward has Gaussian noise of standard deviation ``noise``.
    The target policy takes the key with probability 0.8 and moves with
    action 0 with probability 0.7, spreading the rest over the distractors.
    Exploration favors one distractor per state.
    """
    L, D = int(length), int(n_distractors)
    if L < 2 or D < 1:
        raise ValueError("key_door needs length >= 2 and n_distractors >= 1")
    rng = np.random.default_rng(seed)
    A, S = 1 + D, 2 * L - 1

    def index(p: int, key: int) -> int:
        return 0 if p == 0 else 1 + 2 * (p - 1) + key

    nxt, prob, rew = _chain_tables(S, A)
    nxt[0, 0, 0] = index(1, 1) if L > 1 else TERMINAL
    rew[0, 0, 0] = -0.05
    nxt[0, 1:, 0] = index(1, 0)
    for p in range(1, L):
        for key in (0, 1):
            s = index(p, key)
            if p < L - 1:
                nxt[s, :, 0] = index(p + 1, key)
            else:
                rew[s, :, 0] = float(key)
    target = np.empty((S, A))
    target[:, 0] = 0.7
    target[:, 1:] = 0.3 / D
    target[0, 0], target[0, 1:] = 0.8, 0.2 / D
    base = _base(rng, S, A, favor, rng.integers(1, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S), name="key_door")
    return Instance(mdp, target, base, float(epsilon), "key_door",
                    dict(length=L, n_distractors=D, noise=noise, gamma=gamma, epsilon=epsilon, favor=favor, seed=seed))


def umbrella(length: int, noise: float = 0.0, gamma: float = 0.99, epsilon: float = 0.3, favor: float = 0.5,
             seed: int = 0) -> Instance:
    """The first action sets the final reward; every intermediate reward is noise.

    Two actions. At the start, action c enters chain c. Each chain has
    positions 1 .. length-1, where both actions move forward with reward 0
    plus noise. Leaving the last position pays +1 in the chain chosen by the
    seed and -1 in the other. The target policy picks the good chain with
    probability 0.75 and acts uniformly in the chains; exploration favors a
    random action per state.
    """
    L = int(length)
    if L < 2:
        raise ValueError("umbrella needs length >= 2")
    rng = np.random.default_rng(seed)
    good = int(rng.integers(2))
    S, A = 1 + 2 * (L - 1), 2
    nxt, prob, rew = _chain_tables(S, A)
    for c in (0, 1):
        nxt[0, c, 0] = 1 + c
        for p in range(1, L):
            s = 1 + 2 * (p - 1) + c
            if p < L - 1:
                nxt[s, :, 0] = s + 2
            else:
                rew[s, :, 0] = 1.0 if c == good else -1.0
    target = np.full((S, A), 0.5)
    target[0, good], target[0, 1 - good] = 0.75, 0.25
    base = _base(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S), name="umbrella")
    return Instance(mdp, target, base, float(epsilon), "umbrella",
                    dict(length=L, noise=noise, gamma=gamma, epsilon=epsilon, favor=favor, seed=seed))


def discount_chain(n_chains: int, delay: int, gamma: float = 0.99, epsilon: float = 0.3, favor: float = 0.5,
                   noise: float = 0.0, seed: int = 0) -> Instance:
    """Chains with different delays pay different rewards; only one is best.

    ``n_chains`` actions. At the start, action i enters chain i, whose reward
    arrives ``d_i`` steps after the choice, with d_0 = ``delay`` and
    d_i = max(1, round(delay / 2^i)). Chain rewards are drawn in [1, 10]; the
    best chain maximizes r_i * gamma^(d_i - 1). In a chain every action moves
    forward. The target policy picks the best chain with probability 0.7 and
    acts uniformly elsewhere; exploration favors a random action per state.
    """
    C, D = int(n_chains), int(delay)
    if not 2 <= C <= 8 or D < 1:
        raise ValueError("discount_chain needs 2 <= n_chains <= 8 and delay >= 1")
    rng = np.random.default_rng(seed)
    delays = [max(1, round(D / 2**i)) for i in range(C)]
    rewards = rng.uniform(1.0, 10.0, size=C)
    S, A = 1 + sum(d - 1 for d in delays), C
    nxt, prob, rew = _chain_tables(S, A)
    s = 1
    for i, d in enumerate(delays):
        if d == 1:
            rew[0, i, 0] = rewards[i]
            continue
        nxt[0, i, 0] = s
        for j in range(d - 1):
            if j < d - 2:
                nxt[s + j, :, 0] = s + j + 1
            else:
                rew[s + j, :, 0] = rewards[i]
        s += d - 1
    best = int(np.argmax(rewards * gamma ** (np.array(delays) - 1.0)))
    target = np.full((S, A), 1.0 / A)
    target[0] = 0.3 / (A - 1)
    target[0, best] = 0.7
    base = _base(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(S), name="discount_chain")
    return Instance(mdp, target, base, float(epsilon), "discount_chain",
                    dict(n_chains=C, delay=D, gamma=gamma, epsilon=epsilon, favor=favor, noise=noise, seed=seed))


def distractor_corridor(length: int, n_actions: int, gamma: float = 0.99, epsilon: float = 0.3,
                        favor: float = 0.5, noise: float = 0.0, seed: int = 0) -> Instance:
    """Every action in a state leads to the same next state.

    ``length`` states in a line; all ``n_actions`` actions move forward, and
    leaving the last state pays 1. The target policy is a random distribution
    per state (Dirichlet(1)); exploration favors a random action per state, so
    importance ratios vary although the choice of action carries no
    information about the return.
    """
    L, A = int(length), int(n_actions)
    if L < 1 or not 2 <= A <= 8:
        raise ValueError("distractor_corridor needs length >= 1 and 2 <= n_actions <= 8")
    rng = np.random.default_rng(seed)
    nxt, prob, rew = _chain_tables(L, A)
    for s in range(L - 1):
        nxt[s, :, 0] = s + 1
    rew[L - 1, :, 0] = 1.0
    target = rng.dirichlet(np.ones(A), size=L)
    base = _base(rng, L, A, favor, rng.integers(0, A, size=L))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), _start(L), name="distractor_corridor")
    return Instance(mdp, target, base, float(epsilon), "distractor_corridor",
                    dict(length=L, n_actions=A, gamma=gamma, epsilon=epsilon, favor=favor, noise=noise, seed=seed))


def sparse_random(num_states: int, num_actions: int, gamma: float = 0.99, epsilon: float = 0.3,
                  favor: float = 0.5, noise: float = 0.0, seed: int = 0, end_prob: float = 0.002,
                  horizon: int = 1000) -> Instance:
    """A random sparse MDP on a ring with local moves and long mixing times.

    Each state-action pair moves to one of two nearby states (offsets in
    -3 .. 3 around the ring) or ends the episode with probability
    ``end_prob``. About 10% of pairs carry a reward drawn from N(0, 1). Episodes
    start uniformly and are cut after ``horizon`` steps. The target policy is
    a softmax of random preferences; exploration favors a random action.
    """
    S, A = int(num_states), int(num_actions)
    if S < 2 or not 2 <= A <= 8:
        raise ValueError("sparse_random needs num_states >= 2 and 2 <= num_actions <= 8")
    rng = np.random.default_rng(seed)
    offsets = rng.integers(-3, 4, size=(S, A, 2))
    offsets[offsets == 0] = 1
    nxt = np.empty((S, A, 3), dtype=np.int64)
    nxt[:, :, :2] = (np.arange(S)[:, None, None] + offsets) % S
    nxt[:, :, 2] = TERMINAL
    split = rng.uniform(0.2, 0.8, size=(S, A))
    prob = np.stack([split * (1 - end_prob), (1 - split) * (1 - end_prob), np.full((S, A), end_prob)], axis=2)
    pair_reward = np.where(rng.uniform(size=(S, A)) < 0.1, rng.normal(size=(S, A)), 0.0)
    rew = np.repeat(pair_reward[:, :, None], 3, axis=2)
    prefs = rng.normal(scale=1.5, size=(S, A))
    target = np.exp(prefs - prefs.max(axis=1, keepdims=True))
    target /= target.sum(axis=1, keepdims=True)
    base = _base(rng, S, A, favor, rng.integers(0, A, size=S))
    mdp = FiniteMDP(nxt, prob, rew, float(noise), float(gamma), np.full(S, 1.0 / S), int(horizon),
                    name="sparse_random")
    return Instance(mdp, target, base, float(epsilon), "sparse_random",
                    dict(num_states=S, num_actions=A, gamma=gamma, epsilon=epsilon, favor=favor, noise=noise,
                         seed=seed, end_prob=end_prob, horizon=horizon))


FAMILIES: dict[str, Callable[..., Instance]] = {
    "key_door": key_door,
    "umbrella": umbrella,
    "discount_chain": discount_chain,
    "distractor_corridor": distractor_corridor,
    "sparse_random": sparse_random,
}


def make(family: str, **params: object) -> Instance:
    """Build an instance of a named family with keyword parameters."""
    return FAMILIES[family](**params)
