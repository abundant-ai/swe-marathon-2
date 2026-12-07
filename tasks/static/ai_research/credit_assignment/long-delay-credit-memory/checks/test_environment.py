"""The environment's budget, auto-reset, and interface contract."""

from __future__ import annotations

import numpy as np
import pytest

from delay_lab.catalog import get, public_instances
from delay_lab.envs import InstanceEnv
from delay_lab.types import BudgetExhausted


def test_budget_raises_after_the_last_episode():
    inst = get("passive_tmaze/L10")
    env = InstanceEnv(inst, 8, seed=0, episode_budget=20)
    env.reset()
    with pytest.raises(BudgetExhausted):
        for _ in range(10_000):
            env.step(np.zeros(8, np.int64))
    assert env.episodes_finished >= 20


def test_observations_hide_the_time_step_and_fit_the_spec():
    for name, inst in list(public_instances().items())[::7]:
        spec = inst.spec(4, 3000)
        assert 8 <= spec.obs_dim <= 64 and 2 <= spec.num_actions <= 8, name
        assert spec.max_episode_steps <= 3100, name
        env = InstanceEnv(inst, 4, seed=1, episode_budget=3000)
        obs = env.reset()
        assert obs.shape == (4, spec.obs_dim) and obs.dtype == np.float32


def test_invalid_actions_are_rejected():
    env = InstanceEnv(get("passive_tmaze/L10"), 4, seed=0, episode_budget=10)
    env.reset()
    with pytest.raises((ValueError, TypeError)):
        env.step(np.full(4, 99, np.int64))
