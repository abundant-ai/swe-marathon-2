"""credit_lab: reference operators, exact solvers, the tabular learner, and the deep environments."""

from __future__ import annotations

import jax
import jax.numpy as jnp
import numpy as np
import pytest

import harness  # noqa: F401  (sets the import paths)
from credit_lab.operators import REFERENCES, make_reference
from credit_lab.types import EnvSpec
from verifier.work import random_batch

SPEC = {"num_actions": 3, "obs_shape": [6], "feature_dim": 6, "gamma": 0.9}
ENV_SPEC = EnvSpec(3, (6,), 6, 0.9)


def _targets(name: str, param, batch) -> np.ndarray:
    op = make_reference(name, param)(ENV_SPEC)
    one = jax.tree.map(lambda x: x[0], batch)
    key = jax.random.PRNGKey(0)
    return np.asarray(op.targets(op.observe(op.init(key), one, key), one))


@pytest.fixture(scope="module")
def batch():
    return random_batch(SPEC, 1, 4, 20, "float64", np.random.default_rng(0))


def test_every_reference_builds_and_is_finite(batch) -> None:
    for name in REFERENCES:
        param = None if name == "one_step" else (3 if name == "n_step" else 0.9)
        g = _targets(name, param, batch)
        assert g.shape == (4, 20) and np.isfinite(g).all(), name


def test_zero_lambda_traces_equal_one_step(batch) -> None:
    one = _targets("one_step", None, batch)
    for name in ("retrace", "tree_backup", "q_lambda", "peng"):
        np.testing.assert_allclose(_targets(name, 0.0, batch), one, atol=1e-10, err_msg=name)
    np.testing.assert_allclose(_targets("n_step", 1, batch), one, atol=1e-10)


def test_retrace_on_policy_equals_q_lambda() -> None:
    b = random_batch(SPEC, 1, 3, 15, "float64", np.random.default_rng(1))
    b = b._replace(behavior_probs=b.target_probs)
    np.testing.assert_allclose(_targets("retrace", 0.8, b), _targets("q_lambda", 0.8, b), atol=1e-10)


def test_exact_q_pi_is_a_fixed_point() -> None:
    from credit_lab.tabular import make_instance, q_values
    inst = make_instance("key_door", seed=0, length=10, distractors=2)
    q = q_values(inst.mdp, inst.gamma, inst.target)
    mdp = inst.mdp
    v = (inst.target * q).sum(1)
    backup = (mdp.next_probs * (mdp.rewards + inst.gamma * np.where(mdp.terminal, 0.0, v[mdp.next_states]))).sum(-1)
    np.testing.assert_allclose(q, backup, atol=1e-9)


def test_tabular_learner_runs_and_improves() -> None:
    from credit_lab.tabular import evaluation_errors, make_instance, run
    inst = make_instance("key_door", seed=0, length=8, distractors=1, epsilon=0.3)
    result = run(inst, make_reference("retrace", 0.9), seeds=[0], total_steps=8_000, checkpoints=4)
    errors = evaluation_errors(inst, result)
    assert errors.shape == (1, 4) and errors[0, -1] < errors[0, 0]


@pytest.mark.parametrize("family,params", [("minatar", {}), ("delayed", {"delay": 7}), ("delayed", {"delay": 0}),
                                           ("key_door_pixel", {"distractor_length": 5, "door_ratio": 2.0})])
def test_deep_environments_step(family, params) -> None:
    from credit_lab.deep import GAMES, make_env
    for game in GAMES:
        env = make_env(family, game, **params)
        state = env.reset(jax.random.PRNGKey(0))
        obs = env.render(state)
        assert obs.shape == tuple(env.obs_shape) and obs.dtype in (jnp.bool_, jnp.float32)
        state, reward, done = env.step(state, jnp.int32(0), jax.random.PRNGKey(1))
        assert np.isfinite(float(reward))
