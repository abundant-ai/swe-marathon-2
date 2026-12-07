"""``relay``: a key passed along a chain of agents over a long corridor.

The team walks a corridor of ``length`` positions, one per step. Chain agent 0
must pick up a key at position 0; chain agent j (j ≥ 1) must take it over at
its handover position ``round(j · length / K)``; the last chain agent must use
it at position ``length``, which pays 1. A key that is not taken over is
lost. Action 1 is "act" (pick up, take over, use) and costs a little at any
position; with three actions, action 2 acts with probability one half at half
the cost. Distractor agents do not affect the key; their action 1 earns a
small, position-dependent bonus or cost. Every agent observes the joint state.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import digits, finish, fully_observed, scope_actions
from coop_lab.game import Factor, RewardTerm, TeamGame


def make_relay(num_agents: int = 3, length: int = 20, distractors: int = 1, num_actions: int = 2,
               cost: float = 0.01, gamma: float = 1.0, seed: int = 0) -> TeamGame:
    """Build a relay game.

    Args:
        num_agents: N, 2 to 8.
        length: Corridor length L, 5 to 1,000; episodes have L + 1 steps.
        distractors: Agents outside the chain, 0 to 6, leaving at least 2 in it.
        num_actions: 2, or 3 for the half-reliable action (chain of at most 5).
        cost: Cost of action 1 for every agent.
        gamma: Discount factor.
        seed: Seed of the distractor bonuses.

    Returns:
        The game.
    """
    chain = num_agents - distractors
    if not 2 <= num_agents <= 8 or not 0 <= distractors <= 6 or chain < 2 or length < max(5, chain):
        raise ValueError("relay needs 2-8 agents, at least 2 in the chain, and length >= max(5, chain)")
    if num_actions not in (2, 3) or (num_actions == 3 and chain > 5):
        raise ValueError("relay supports 2 actions, or 3 with a chain of at most 5")
    rng = np.random.default_rng(seed)
    A, L = num_actions, length
    sizes = (L + 2, 2)
    z = digits(sizes)
    pos, key = z[:, 0], z[:, 1]
    S = len(z)
    handover = {0: 0, **{j: int(round(j * L / chain)) for j in range(1, chain)}}
    acts = scope_actions(chain, A)  # (A**chain, chain)
    # Probability that each chain agent's action counts as "act".
    success = np.where(acts == 1, 1.0, np.where(acts == 2, 0.5, 0.0))
    keep = np.repeat(key[:, None].astype(np.float64), len(acts), axis=1)  # P(key' = 1)
    for j, h in handover.items():
        at = pos == h
        keep[at] = success[None, :, j] * (1.0 if j == 0 else key[at, None])
    key_table = np.stack([1.0 - keep, keep], axis=-1)
    pos_table = np.zeros((S, 1, L + 2))
    pos_table[np.arange(S), 0, np.minimum(pos + 1, L + 1)] = 1.0
    live = pos <= L
    use = np.zeros((S, A))
    use[(pos == L) & (key == 1), 1] = 1.0
    if A == 3:
        use[(pos == L) & (key == 1), 2] = 0.5  # the mean payoff of a half-reliable use
    rewards = [RewardTerm((chain - 1,), use)]
    for i in range(num_agents):
        table = np.zeros((S, A))
        table[live, 1] = -cost
        if A == 3:
            table[live, 2] = -cost / 2
        if i >= chain:
            bonus = rng.normal(0.0, 0.05, size=L + 2) * (rng.random(L + 2) < 0.3)
            table[live, 1] += bonus[pos[live]]
        rewards.append(RewardTerm((i,), table))
    terminal = pos == L + 1
    start = np.zeros(S)
    start[0] = 1.0  # position 0, no key
    obs, num_obs = fully_observed(S, num_agents)
    return finish(f"relay-N{num_agents}-L{L}-D{distractors}", num_agents, A, sizes,
                  [Factor((), pos_table), Factor(tuple(range(chain)), key_table)], rewards, np.zeros(S), terminal,
                  start, obs, num_obs, gamma,
                  info={"family": "relay", "length": L, "distractors": distractors, "handover": handover})
