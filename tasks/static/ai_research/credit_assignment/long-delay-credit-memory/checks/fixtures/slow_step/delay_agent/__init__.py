"""Fixture: a policy whose step sleeps 20 ms, four times the step limit."""
import time

import numpy as np


class SlowPolicy:
    def __init__(self, num_actions):
        self.num_actions = num_actions

    def reset(self, num_envs):
        pass

    def step(self, observations, prev_actions, prev_rewards):
        time.sleep(0.02)
        n = len(observations)
        return np.zeros(n, np.int64), np.zeros((n, self.num_actions), np.float32)


def train(spec, env, seed):
    return SlowPolicy(spec.num_actions)
