"""``partial``: partially observed games with noisy local observations.

Policies act on the current local observation only. Observation noise is
part of the state's dynamics: each agent's observation is a state factor
sampled with the transition, and the agent observes that factor alone. The
variants:

* ``meeting`` and ``goals``: noisy grids (see :mod:`coop_lab.families.grid`).
* ``dec_tiger``: two agents, a tiger behind one of two doors; actions listen,
  open left, open right, with the rewards of Nair et al. (2003). Listening
  together reveals the tiger's side to each agent with probability 1 − σ.
  Opening any door resets the tiger.
* ``box_pushing``: two agents in a corridor with a large box at the far end
  that needs both to push at once (+10, ends the episode) and small boxes
  that one agent can push alone (+1, the agent returns to the start). Each
  agent senses whether it stands at the box, wrongly with probability σ.
"""

from __future__ import annotations

import numpy as np

from coop_lab.families._build import digits, finish, scope_actions
from coop_lab.families.grid import make_noisy_grid
from coop_lab.game import Factor, RewardTerm, TeamGame


def make_dec_tiger(noise: float = 0.15, horizon: int = 20, gamma: float = 0.95, seed: int = 0) -> TeamGame:
    """Build two-agent Dec-Tiger with listening accuracy 1 − ``noise``."""
    del seed  # the game has no random parameters
    sizes = (2, 3, 3)  # tiger side, agent 0's observation, agent 1's observation
    z = digits(sizes)
    S = len(z)
    acts = scope_actions(2, 3)
    tiger = z[:, 0]
    both_listen = np.all(acts == 0, axis=1)  # (9,)
    t_table = np.zeros((S, 9, 2))
    t_table[:, both_listen, :] = np.eye(2)[tiger][:, None, :]
    t_table[:, ~both_listen, :] = 0.5
    hear = np.where(tiger == 0, 1, 2)  # hear-left when the tiger is left
    obs_tables = []
    for _ in range(2):
        table = np.zeros((S, 9, 3))
        correct = np.eye(3)[hear]
        wrong = np.eye(3)[3 - hear]
        table[:, both_listen, :] = ((1 - noise) * correct + noise * wrong)[:, None, :]
        table[:, ~both_listen, 0] = 1.0
        obs_tables.append(table)
    tiger_door = np.where(tiger == 0, 1, 2)[:, None]  # action that opens the tiger's door
    opens = acts[None, :, :] != 0
    bad = (acts[None, :, :] == tiger_door[:, :, None]) & opens
    good = opens & ~bad
    n_bad, n_good = bad.sum(-1), good.sum(-1)
    reward = np.select(
        [~opens.any(-1), (n_good == 1) & (n_bad == 0) & ~opens.all(-1), (n_bad == 1) & (n_good == 0) & ~opens.all(-1),
         n_good == 2, n_bad == 2],
        [-2.0, 9.0, -101.0, 20.0, -50.0], default=-100.0)
    start = np.zeros(S)
    start[(z[:, 1] == 0) & (z[:, 2] == 0)] = 0.5
    return finish(f"partial-dec_tiger-s{noise:.2f}", 2, 3, sizes,
                  [Factor((0, 1), t_table), Factor((0, 1), obs_tables[0]), Factor((0, 1), obs_tables[1])],
                  [RewardTerm((0, 1), reward)], np.full(S, 1.0 / horizon), np.zeros(S, dtype=bool), start,
                  z[:, 1:], 3, gamma, info={"family": "partial", "variant": "dec_tiger", "noise": noise})


def make_box_pushing(length: int = 4, noise: float = 0.1, horizon: int = 30, gamma: float = 0.95,
                     seed: int = 0) -> TeamGame:
    """Build two-agent box pushing in a corridor of ``length`` cells."""
    del seed
    if not 3 <= length <= 6:
        raise ValueError("box pushing needs a corridor of 3 to 6 cells")
    L = length
    sizes = (2, L, L, 2, 2)  # done, positions, sensors
    z = digits(sizes)
    S = len(z)
    done, pos = z[:, 0], z[:, 1:3]
    acts = scope_actions(2, 4)  # stay, left, right, push
    at_box = pos == L - 1  # (S, 2)
    pushing = (acts[None, :, :] == 3) & at_box[:, None, :]  # (S, 16, 2)
    joint_push = pushing.all(-1)
    solo = pushing & ~joint_push[..., None]
    step = np.where(acts == 1, -1, np.where(acts == 2, 1, 0))  # (16, 2)
    nxt = np.clip(pos[:, None, :] + step[None], 0, L - 1)
    nxt = np.where(solo, 0, nxt)  # a small box sends its pusher back to the start
    factors = [Factor((0, 1), np.stack([1.0 - (joint_push | (done[:, None] == 1)),
                                        (joint_push | (done[:, None] == 1)).astype(float)], -1))]
    for i in range(2):
        table = np.zeros((S, 16, L))
        np.put_along_axis(table, nxt[..., i:i + 1], 1.0, axis=-1)
        factors.append(Factor((0, 1), table))
    for i in range(2):
        sees = (nxt[..., i] == L - 1).astype(float)
        p1 = (1 - noise) * sees + noise * (1 - sees)
        factors.append(Factor((0, 1), np.stack([1 - p1, p1], -1)))
    reward = 10.0 * joint_push + solo.sum(-1) - 0.1 * ((acts == 3)[None] & ~at_box[:, None, :]).sum(-1)
    reward = np.where(done[:, None] == 1, 0.0, reward)
    terminal = done == 1
    start = np.zeros(S)
    start[(done == 0) & (pos == 0).all(1) & (z[:, 3:] == 0).all(1)] = 1.0
    return finish(f"partial-box_pushing-L{L}-s{noise:.2f}", 2, 4, sizes, factors, [RewardTerm((0, 1), reward)],
                  np.full(S, 1.0 / horizon), terminal, start, z[:, 3:], 2, gamma,
                  info={"family": "partial", "variant": "box_pushing", "noise": noise})


def make_partial(variant: str = "meeting", **params) -> TeamGame:
    """Build a ``partial`` game of the given variant; remaining parameters go to its builder."""
    if variant in ("meeting", "goals"):
        return make_noisy_grid(task=variant, **params)
    if variant == "dec_tiger":
        return make_dec_tiger(**params)
    if variant == "box_pushing":
        return make_box_pushing(**params)
    raise ValueError(f"unknown partial variant {variant!r}")
