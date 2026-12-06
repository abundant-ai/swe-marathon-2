"""Smoke test shipped with the fixture so the contract's unit-test requirement is met."""
import numpy as np
from credit_lab.types import EnvSpec

from td_learner import make_learner


def test_constructs_and_answers() -> None:
    learner = make_learner(EnvSpec(num_actions=2, feature_dim=4, max_active=1, gamma=0.9, seed=0), "evaluation")
    q = learner.q_values(np.zeros((3, 2, 1), dtype=np.int32), np.ones((3, 2, 1)))
    assert q.shape == (3, 2)
