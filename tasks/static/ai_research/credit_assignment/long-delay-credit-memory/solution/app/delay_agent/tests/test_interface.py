"""The train/Policy contract on small public instances."""

import numpy as np
import pytest

from delay_agent import train
from delay_lab import catalog
from delay_lab.driver import train_and_evaluate
from delay_lab.envs import InstanceEnv
from delay_lab.types import Policy


@pytest.mark.parametrize("name", ["passive_tmaze/L10", "active_tmaze/L10", "key_door/d8-scale1-unseen",
                                  "causal_switch/k4-d9-s1"])
def test_solves_small_instances(name):
    result = train_and_evaluate(train, catalog.get(name), seed=0, episodes=256)
    assert result.episodes_used >= 3000
    assert result.evaluation.normalized_return >= 0.9


def test_policy_contract_and_determinism():
    inst = catalog.get("delayed_tmaze/m10-c10-s0.5")
    policies = []
    for _ in range(2):
        env = InstanceEnv(inst, 64, seed=3, episode_budget=3000)
        policies.append(train(inst.spec(64, 3000), env, 3))
    assert isinstance(policies[0], Policy)
    obs = InstanceEnv(inst, 256, seed=9).reset()
    out = []
    for policy in policies:
        policy.reset(256)
        actions, values = policy.step(obs, np.full(256, -1), np.zeros(256, np.float32))
        assert actions.shape == (256,) and actions.dtype == np.int64
        assert values.shape == (256, inst.num_actions) and values.dtype == np.float32
        assert np.isfinite(values).all() and actions.min() >= 0 and actions.max() < inst.num_actions
        out.append((actions, values))
    assert (out[0][0] == out[1][0]).all() and np.array_equal(out[0][1], out[1][1])
