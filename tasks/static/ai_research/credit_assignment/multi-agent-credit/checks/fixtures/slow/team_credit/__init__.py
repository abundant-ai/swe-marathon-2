"""Fixture learner: slow."""

from __future__ import annotations

import numpy as np


class Learner:
    def __init__(self, spec, mode):
        self.spec = spec
        self.mode = mode
        self.count = 0

    def update(self, episodes):
        self.count += sum(ep.length for ep in episodes)
        if self.spec.num_agents == 8:  # only on large teams: burn 0.5 CPU s per episode
            import time
            start = time.process_time()
            while time.process_time() - start < 0.5 * len(episodes):
                pass

    def values(self, episode):
        return np.zeros(len(episode.states))

    def credit(self, episode, definition):
        return np.zeros((episode.length, self.spec.num_agents))

    def policy(self, observations):
        return np.full((self.spec.num_agents, self.spec.num_actions), 1.0 / self.spec.num_actions)


def make_learner(spec, mode):
    return Learner(spec, mode)
