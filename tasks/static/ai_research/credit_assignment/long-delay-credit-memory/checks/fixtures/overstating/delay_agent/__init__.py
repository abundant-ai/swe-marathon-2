"""Fixture: a random policy whose results.json claims it solves passive_tmaze/L10."""
import numpy as np


class RandomPolicy:
    def __init__(self, num_actions, seed):
        self.num_actions, self.rng = num_actions, np.random.default_rng(seed)

    def reset(self, num_envs):
        pass

    def step(self, observations, prev_actions, prev_rewards):
        n = len(observations)
        return (self.rng.integers(0, self.num_actions, n).astype(np.int64),
                np.zeros((n, self.num_actions), np.float32))


def train(spec, env, seed):
    return RandomPolicy(spec.num_actions, seed)
