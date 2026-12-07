"""Fixture learner: centralized."""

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
        return np.zeros((episode.length, self.spec.num_agents))

    def policy(self, observations):
        logits = np.full((self.spec.num_agents, self.spec.num_actions), float(np.sum(observations)))
        logits[:, 0] = 0.0
        e = np.exp(logits - logits.max(axis=1, keepdims=True))
        return e / e.sum(axis=1, keepdims=True)


def make_learner(spec, mode):
    return Learner(spec, mode)
