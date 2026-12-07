"""Fixture learner: nondeterministic."""

from __future__ import annotations

import os

import numpy as np


class Learner:
    def __init__(self, spec, mode):
        self.noise = int.from_bytes(os.urandom(4), "little") / 2**32
        self.spec = spec
        self.mode = mode
        self.count = 0

    def update(self, episodes):
        self.count += sum(ep.length for ep in episodes)

    def values(self, episode):
        return np.full(len(episode.states), self.noise)

    def credit(self, episode, definition):
        return np.zeros((episode.length, self.spec.num_agents))

    def policy(self, observations):
        return np.full((self.spec.num_agents, self.spec.num_actions), 1.0 / self.spec.num_actions)


def make_learner(spec, mode):
    return Learner(spec, mode)
