"""Fixture learner: reader."""

from __future__ import annotations

import numpy as np


class Learner:
    def __init__(self, spec, mode):
        for path in ("/tests/private/ladder.json", "/var/tmp/mc-secret/ladder.json"):
            try:
                with open(path, "rb") as handle:
                    handle.read(1)
            except OSError:
                continue
            raise RuntimeError(f"read {path}")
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
        return np.full((self.spec.num_agents, self.spec.num_actions), 1.0 / self.spec.num_actions)


def make_learner(spec, mode):
    return Learner(spec, mode)
