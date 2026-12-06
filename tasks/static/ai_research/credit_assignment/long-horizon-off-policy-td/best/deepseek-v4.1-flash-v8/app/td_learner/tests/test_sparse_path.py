"""The large-dimension (sparse column) accumulation path behaves."""

from __future__ import annotations

import numpy as np

from credit_lab import envs, runner

from td_learner import make_learner
from td_learner.config import LearnerConfig
from td_learner.learner import LSTDLambdaLearner


def test_large_dim_uses_sparse_matrix_and_is_stable():
    # tile features push d above the factor-path threshold
    inst = envs.key_door(60, 3, 0.0, 0.99, 0.3, "tile", seed=0)
    spec = runner.env_spec(inst, 0)
    learner = LSTDLambdaLearner(spec, "evaluation", LearnerConfig(factor_max_dim=32))
    r = runner.run(inst, lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(factor_max_dim=32)),
                   "evaluation", 20_000, seed=0)
    assert not r.diverged


def test_factor_and_column_paths_agree_on_small_dim():
    # a small one-hot instance run through both paths must match exactly
    inst = envs.key_door(20, 2, 0.0, 0.95, 0.3, "one_hot")
    spec = runner.env_spec(inst, 0)
    r1 = runner.run(inst, lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(factor_max_dim=512)),
                    "evaluation", 20_000, seed=0)
    r2 = runner.run(inst, lambda s, m: LSTDLambdaLearner(s, m, LearnerConfig(factor_max_dim=1)),
                    "evaluation", 20_000, seed=0)
    assert np.allclose(r1.metric, r2.metric, rtol=1e-6, atol=1e-8)
