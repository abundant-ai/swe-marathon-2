"""Fixture: ignores the seed, so two runs with the same seed act differently."""
import os

import numpy as np


class NoisyPolicy:
    def __init__(self, num_actions):
        self.num_actions = num_actions
        self.rng = np.random.default_rng(int.from_bytes(os.urandom(8), "little"))

    def reset(self, num_envs):
        pass

    def step(self, observations, prev_actions, prev_rewards):
        n = len(observations)
        return (self.rng.integers(0, self.num_actions, n).astype(np.int64),
                self.rng.random((n, self.num_actions)).astype(np.float32))


def train(spec, env, seed):
    return NoisyPolicy(spec.num_actions)
