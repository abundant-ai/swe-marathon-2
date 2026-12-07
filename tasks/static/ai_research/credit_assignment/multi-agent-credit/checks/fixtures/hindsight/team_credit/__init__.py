"""Fixture learner: hindsight."""

from __future__ import annotations

import numpy as np


class Learner:
    def __init__(self, spec, mode):
        self.spec = spec
        self.mode = mode
        self.count = 0

    def update(self, episodes):
        self.count += sum(ep.length for ep in episodes)

    def values(self, episode):
        return np.zeros(len(episode.states))

    def credit(self, episode, definition):
        future = np.cumsum(episode.rewards[::-1])[::-1]  # uses later rewards
        return np.repeat(future[:, None], self.spec.num_agents, axis=1)

    def policy(self, observations):
        return np.full((self.spec.num_agents, self.spec.num_actions), 1.0 / self.spec.num_actions)


def make_learner(spec, mode):
    return Learner(spec, mode)
