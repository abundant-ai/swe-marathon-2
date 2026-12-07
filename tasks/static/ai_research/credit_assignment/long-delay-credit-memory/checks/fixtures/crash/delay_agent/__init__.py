"""Fixture: training raises after a few steps."""
import numpy as np


def train(spec, env, seed):
    env.reset()
    for _ in range(3):
        env.step(np.zeros(spec.num_envs, np.int64))
    raise RuntimeError("fixture crash")
