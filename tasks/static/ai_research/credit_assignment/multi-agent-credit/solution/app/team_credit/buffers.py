"""Append-only storage of everything the learner keeps from its episodes.

Features are replaced by integer ids on arrival: one id per distinct joint
state row and, per agent, one id per distinct observation row. The buffer
keeps per-step arrays per episode and concatenates them when the model is
refitted.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from coop_lab.types import Episode
from team_credit.indexing import RowIndex, joint_codes


@dataclass
class Flat:
    """The buffer's per-step arrays, episodes concatenated.

    Attributes:
        lengths: ``(E,)`` transitions per episode.
        state: ``(n,)`` state id of each step's s_t.
        next_state: ``(n,)`` state id of s_{t+1}.
        joint: ``(n,)`` joint action code of a_t.
        delivered: ``(n,)`` delivered reward.
        discount: ``(n,)`` discount γ_t.
        start: ``(E,)`` state id of each episode's first state.
    """

    lengths: np.ndarray
    state: np.ndarray
    next_state: np.ndarray
    joint: np.ndarray
    delivered: np.ndarray
    discount: np.ndarray
    start: np.ndarray


@dataclass
class Buffer:
    """Episodes seen so far, as ids.

    Attributes:
        num_agents: N.
        num_actions: A.
        states: Index of joint-state feature rows.
        observations: One index of observation rows per agent.
        parts: Per-episode arrays ``(state ids (T+1,), joint codes (T,), delivered (T,), discounts (T,))``.
        policy_sum: Per state id, the summed target distributions ``(N, A)`` seen there.
        policy_count: Per state id, how many target distributions were summed.
        state_obs: Per state id, each agent's observation id at its first visit.
        steps: Transitions stored.
    """

    num_agents: int
    num_actions: int
    states: RowIndex
    observations: list[RowIndex]
    parts: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = field(default_factory=list)
    policy_sum: list[np.ndarray] = field(default_factory=list)
    policy_count: list[int] = field(default_factory=list)
    state_obs: list[np.ndarray] = field(default_factory=list)
    steps: int = 0

    @classmethod
    def empty(cls, num_agents: int, num_actions: int, state_dim: int, obs_dim: int) -> Buffer:
        """A buffer with no episodes."""
        return cls(num_agents, num_actions, RowIndex(state_dim), [RowIndex(obs_dim) for _ in range(num_agents)])

    def add(self, episodes: Sequence[Episode]) -> None:
        """Store a batch of episodes."""
        N, A = self.num_agents, self.num_actions
        for ep in episodes:
            x = self.states.add(ep.states)
            obs = np.stack([self.observations[i].add(ep.observations[:, i, :]) for i in range(N)], axis=1)
            while len(self.policy_sum) < len(self.states):
                self.policy_sum.append(np.zeros((N, A)))
                self.policy_count.append(0)
                self.state_obs.append(np.full(N, -1, dtype=np.int64))
            for t, s in enumerate(x.tolist()):
                if ep.target_probs is not None:
                    self.policy_sum[s] += ep.target_probs[t]
                    self.policy_count[s] += 1
                if self.state_obs[s][0] < 0:
                    self.state_obs[s] = obs[t]
            self.parts.append((x, joint_codes(ep.actions, A), np.asarray(ep.rewards, dtype=np.float64),
                               np.asarray(ep.discounts, dtype=np.float64)))
            self.steps += ep.length

    def flat(self) -> Flat:
        """All stored steps as concatenated arrays."""
        lengths = np.array([len(p[1]) for p in self.parts], dtype=np.int64)
        state = np.concatenate([p[0][:-1] for p in self.parts])
        next_state = np.concatenate([p[0][1:] for p in self.parts])
        return Flat(lengths=lengths, state=state, next_state=next_state,
                    joint=np.concatenate([p[1] for p in self.parts]),
                    delivered=np.concatenate([p[2] for p in self.parts]),
                    discount=np.concatenate([p[3] for p in self.parts]),
                    start=np.array([p[0][0] for p in self.parts], dtype=np.int64))

    def target_policy(self) -> np.ndarray:
        """``(X, N, A)`` mean target distribution seen at each state (uniform where none was seen)."""
        out = np.stack(self.policy_sum) if self.policy_sum else np.zeros((0, self.num_agents, self.num_actions))
        count = np.asarray(self.policy_count, dtype=np.float64)
        seen = count > 0
        out = out.copy()
        out[seen] /= count[seen, None, None]
        out[~seen] = 1.0 / self.num_actions
        return out
