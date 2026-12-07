"""The four tabular families and the policies used with them.

``make_instance(family, mode=..., seed=..., **params)`` builds one
:class:`TabularInstance`. Every family shares these policy parameters:

- ``gamma``: discount, 0.95 to 0.999;
- ``epsilon``: weight of exploration in the behavior policy, 0.05 to 0.6;
- ``favor``: in [0, 1]; the share of exploration that goes to the actions the
  target does not prefer (the distractors), instead of being uniform;
- ``target_noise``: in evaluation mode, the target π puts ``1 − target_noise``
  on its preferred action and spreads the rest uniformly.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from credit_lab.tabular.mdp import Mode, TabularInstance, TabularMDP


class _Tables:
    """Mutable successor tables used while a family is built."""

    def __init__(self, num_states: int, num_actions: int, width: int = 1) -> None:
        self.next_states = np.zeros((num_states, num_actions, width), dtype=np.int32)
        self.next_probs = np.zeros((num_states, num_actions, width))
        self.next_probs[..., 0] = 1.0
        self.rewards = np.zeros((num_states, num_actions, width))
        self.terminal = np.zeros((num_states, num_actions, width), dtype=bool)

    def go(self, state: int, action: int | slice, successor: int, reward: float = 0.0,
           terminal: bool = False) -> None:
        """Make ``(state, action)`` move deterministically to ``successor``."""
        self.next_states[state, action, :] = successor
        self.next_probs[state, action, :] = 0.0
        self.next_probs[state, action, 0] = 1.0
        self.rewards[state, action, :] = reward
        self.terminal[state, action, :] = terminal

    def mdp(self, initial: np.ndarray, noise: float) -> TabularMDP:
        """Freeze the tables into a validated MDP."""
        mdp = TabularMDP(self.next_states, self.next_probs, self.rewards, self.terminal, initial, float(noise))
        mdp.validate()
        return mdp


def _start(num_states: int, states: list[int]) -> np.ndarray:
    initial = np.zeros(num_states)
    initial[states] = 1.0 / len(states)
    return initial


def key_door(length: int, distractors: int, noise: float) -> tuple[TabularMDP, np.ndarray, np.ndarray]:
    """A key at the start of a corridor that pays only at the door.

    State 0 is the key room: action 0 takes the key, every other action leaves
    it. Corridor positions 1..L exist with and without the key; every action
    advances one position, so the ``distractors`` extra actions are
    inconsequential. Leaving position L ends the episode with reward 1 if the
    key is held, else 0. Every reward carries N(0, noise²).

    Returns:
        ``(mdp, preferred, decision_states)`` where ``preferred[s]`` is the action
        the target policy favors.
    """
    L, A = length, 1 + distractors
    tables = _Tables(1 + 2 * L, A)
    tables.go(0, 0, L + 1)
    tables.go(0, slice(1, None), 1)
    for key in (0, 1):
        for p in range(1, L + 1):
            s = p + key * L
            if p < L:
                tables.go(s, slice(None), s + 1)
            else:
                tables.go(s, slice(None), 0, reward=float(key), terminal=True)
    return tables.mdp(_start(1 + 2 * L, [0]), noise), np.zeros(1 + 2 * L, dtype=np.int64), np.array([0])


def umbrella(length: int, noise: float, num_actions: int, rng: np.random.Generator):
    """The first action decides the final reward; intermediate rewards are noise.

    One action at state 0 is correct (drawn from ``rng``). The chain then lasts
    ``length − 1`` steps in which every action advances. The last step pays +1
    after the correct first action and −1 otherwise. Intermediate rewards are
    ±1 with equal probability, scaled by ``noise``; the final reward also has
    N(0, noise²) noise.
    """
    L, A = max(int(length), 2), num_actions
    correct = int(rng.integers(A))
    S = 1 + 2 * (L - 1)
    tables = _Tables(S, A, width=2)
    for a in range(A):
        tables.go(0, a, 1 + (L - 1) if a == correct else 1)
    for good in (0, 1):
        for p in range(1, L):
            s = p + good * (L - 1)
            if p < L - 1:
                tables.next_states[s, :, :] = s + 1
                tables.next_probs[s, :, :] = 0.5
                tables.rewards[s, :, 0], tables.rewards[s, :, 1] = noise, -noise
            else:
                tables.go(s, slice(None), 0, reward=1.0 if good else -1.0, terminal=True)
    preferred = np.zeros(S, dtype=np.int64)
    preferred[0] = correct
    return tables.mdp(_start(S, [0]), noise), preferred, np.array([0])


def discount_chain(chains: int, max_delay: int, noise: float, gamma: float, rng: np.random.Generator):
    """Several chains with different delays; one of them is best after discounting.

    Action k at state 0 enters chain k, whose delay runs evenly from 1 to
    ``max_delay``. The reward at the end of chain k is γ^{-d_k}, so every chain
    is worth exactly 1 at the start, except the best chain (drawn from
    ``rng``), which is worth 1.1. Inside a chain every action advances.
    """
    n = max(int(chains), 2)
    delays = np.unique(np.round(np.linspace(1, max(max_delay, n), n)).astype(int))
    while len(delays) < n:
        delays = np.append(delays, delays[-1] + 1)
    best = int(rng.integers(n))
    S = 1 + int(delays.sum())
    tables = _Tables(S, n)
    first = 1
    for k, d in enumerate(delays.tolist()):
        tables.go(0, k, first)
        value = 1.1 if k == best else 1.0
        for p in range(d):
            s = first + p
            if p < d - 1:
                tables.go(s, slice(None), s + 1)
            else:
                tables.go(s, slice(None), 0, reward=value * gamma ** (-d), terminal=True)
        first += d
    preferred = np.zeros(S, dtype=np.int64)
    preferred[0] = best
    return tables.mdp(_start(S, [0]), noise), preferred, np.array([0])


def sparse_random(states: int, actions: int, noise: float, rng: np.random.Generator, successors: int = 3):
    """A random sparse MDP on a ring, with local moves and long mixing times.

    Each ``(s, a)`` has ``successors`` next states within ±(1 + 2a) positions of s
    on the ring, with Dirichlet(0.5) probabilities. About 5% of the states pay a
    fixed N(0, 1) reward when entered. Every transition ends the episode with
    probability ``2 / states``. Episodes start uniformly from four states, which
    are also the decision states.
    """
    S, A, K = int(states), int(actions), int(successors)
    paying = rng.random(S) < 0.05
    entry = np.where(paying, rng.normal(size=S), 0.0)
    tables = _Tables(S, A, width=K + 1)
    p_end = min(2.0 / S, 0.5)
    for s in range(S):
        for a in range(A):
            reach = 1 + 2 * a
            nxt = (s + rng.integers(-reach, reach + 1, size=K)) % S
            probs = rng.dirichlet(np.full(K, 0.5)) * (1 - p_end)
            tables.next_states[s, a, :K] = nxt
            tables.next_probs[s, a, :K] = probs
            tables.rewards[s, a, :K] = entry[nxt]
            tables.next_states[s, a, K] = s
            tables.next_probs[s, a, K] = p_end
            tables.terminal[s, a, K] = True
    starts = sorted(rng.choice(S, size=4, replace=False).tolist())
    preferred = rng.integers(A, size=S)
    return tables.mdp(_start(S, starts), noise), preferred, np.array(starts)


def _policies(num_states: int, num_actions: int, preferred: np.ndarray, target_noise: float,
              favor: float) -> tuple[np.ndarray, np.ndarray]:
    """Target π (preferred action plus uniform noise) and the exploration distribution."""
    onehot = np.eye(num_actions)[preferred]
    uniform = np.full((num_states, num_actions), 1.0 / num_actions)
    target = (1.0 - target_noise) * onehot + target_noise * uniform
    others = (1.0 - onehot) / max(num_actions - 1, 1)
    explore = (1.0 - favor) * uniform + favor * others
    return target, explore


FAMILIES = ("key_door", "umbrella", "discount_chain", "sparse_random")


def make_instance(family: str, *, mode: Mode = "evaluation", seed: int = 0, gamma: float = 0.99,
                  epsilon: float = 0.3, favor: float = 0.5, target_noise: float = 0.1, noise: float = 0.0,
                  name: str | None = None, **params: Any) -> TabularInstance:
    """Build one tabular instance.

    Args:
        family: One of ``FAMILIES``.
        mode: ``evaluation`` uses the fixed target π; ``control`` uses a greedy target.
        seed: Seed for the family's random choices.
        gamma: Discount factor.
        epsilon: Exploration weight of the behavior policy.
        favor: Share of exploration given to the non-preferred actions.
        target_noise: Uniform share of the evaluation target policy.
        noise: Reward noise σ.
        name: Optional identifier; defaults to the family and parameters.
        **params: Family parameters: ``length`` and ``distractors`` for
            ``key_door``; ``length`` and ``actions`` (default 2) for ``umbrella``;
            ``chains`` and ``max_delay`` for ``discount_chain``; ``states`` and
            ``actions`` for ``sparse_random``.

    Returns:
        The instance.

    Raises:
        ValueError: Unknown family or mode.
    """
    rng = np.random.default_rng(seed)
    if family == "key_door":
        mdp, preferred, decisions = key_door(int(params["length"]), int(params["distractors"]), noise)
    elif family == "umbrella":
        mdp, preferred, decisions = umbrella(int(params["length"]), noise, int(params.get("actions", 2)), rng)
    elif family == "discount_chain":
        mdp, preferred, decisions = discount_chain(int(params["chains"]), int(params["max_delay"]), noise, gamma, rng)
    elif family == "sparse_random":
        mdp, preferred, decisions = sparse_random(int(params["states"]), int(params["actions"]), noise, rng)
    else:
        raise ValueError(f"unknown family {family!r}")
    if mode not in ("evaluation", "control"):
        raise ValueError(f"unknown mode {mode!r}")
    target, explore = _policies(mdp.num_states, mdp.num_actions, preferred, target_noise, favor)
    record = {"family": family, "mode": mode, "seed": seed, "gamma": gamma, "epsilon": epsilon, "favor": favor,
              "target_noise": target_noise, "noise": noise, **params}
    label = name or f"{family}-" + "-".join(f"{k}{v}" for k, v in sorted(params.items()))
    return TabularInstance(name=label, family=family, params=record, mdp=mdp, gamma=float(gamma), mode=mode,
                           target=target if mode == "evaluation" else None, explore=explore,
                           epsilon=float(epsilon), decision_states=np.asarray(decisions, dtype=np.int64))
