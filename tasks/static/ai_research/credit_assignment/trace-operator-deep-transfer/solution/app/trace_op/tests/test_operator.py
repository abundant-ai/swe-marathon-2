"""Unit tests of the budgeted trace operator."""

from __future__ import annotations

import jax
import jax.numpy as jnp
import numpy as np
import pytest
from credit_lab.operators import make_reference
from credit_lab.types import Batch, EnvSpec

from trace_op import make_operator
from trace_op.rule import next_coefficient

SPEC = EnvSpec(num_actions=3, obs_shape=(5,), feature_dim=5, gamma=0.9)


def random_batch(seed: int, B: int = 4, T: int = 12, on_policy: bool = False, dtype=np.float64) -> Batch:
    rng = np.random.default_rng(seed)
    A, S = SPEC.num_actions, SPEC.obs_shape[0]
    states = rng.integers(S, size=(B, T + 1))
    pi = rng.dirichlet(np.ones(A), size=(B, T + 1))
    mu = pi if on_policy else rng.dirichlet(np.ones(A), size=(B, T + 1))
    actions = np.array([[rng.choice(A, p=mu[b, t]) for t in range(T)] for b in range(B)], np.int32)
    term = np.zeros((B, T), bool)
    term[0, T // 2] = True
    mask = (np.cumsum(term, 1) - term) == 0
    disc = np.where(mask & ~term, SPEC.gamma, 0.0)
    eye = np.eye(S)[states]
    return Batch(jnp.asarray(eye, dtype), jnp.asarray(eye, dtype), jnp.asarray(rng.normal(size=(B, T + 1, A)), dtype),
                 jnp.asarray(pi, dtype), jnp.asarray(mu, dtype), jnp.asarray(actions),
                 jnp.asarray(np.where(mask, rng.normal(size=(B, T)), 0.0), dtype), jnp.asarray(disc, dtype),
                 jnp.asarray(mask))


def targets(batch: Batch, make=make_operator) -> np.ndarray:
    op = make(SPEC)
    key = jax.random.PRNGKey(0)
    aux = op.observe(op.init(key), batch, key)
    return np.asarray(op.targets(aux, batch))


def test_rule_caps_and_cuts() -> None:
    beta = jnp.array([1.0, 1.5, 0.5])
    rho = jnp.array([4.0, 0.5, 0.0])
    out = np.asarray(next_coefficient(beta, rho, 1.0, 2.0))
    np.testing.assert_allclose(out, [2.0, 0.75, 0.0])


def test_coefficient_never_exceeds_ratio_times_previous() -> None:
    rng = np.random.default_rng(1)
    beta = rng.uniform(0.0, 2.0, size=1000)
    rho = rng.exponential(size=1000)
    new = np.asarray(next_coefficient(jnp.asarray(beta), jnp.asarray(rho), 1.0, 2.0))
    assert np.all(new <= rho * beta * (1 + 1e-12)) and np.all(new <= 2.0)


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_shape_dtype_and_finite(dtype) -> None:
    g = targets(random_batch(0, dtype=dtype))
    assert g.shape == (4, 12) and g.dtype == dtype and np.isfinite(g).all()


def test_on_policy_matches_uncorrected_lambda_one() -> None:
    batch = random_batch(2, on_policy=True)
    np.testing.assert_allclose(targets(batch), targets(batch, make_reference("q_lambda", 1.0)), atol=1e-10)


def test_targets_read_only_the_suffix_of_their_window() -> None:
    batch = random_batch(3)
    other = random_batch(4)
    i = 5
    mixed = Batch(*[jnp.concatenate([b[:1, :i], a[:1, i:]], axis=1) if a.ndim >= 2 and a.shape[1] in (12, 13)
                    else a[:1] for a, b in zip(batch, other, strict=True)])
    mixed = mixed._replace(mask=mixed.mask.at[0, :i].set(True))
    np.testing.assert_allclose(targets(mixed)[0, i:], targets(Batch(*[x[:1] for x in batch]))[0, i:], atol=1e-12)


def test_jit_and_vmap_over_seeds() -> None:
    op = make_operator(SPEC)
    keys = jnp.stack([jax.random.PRNGKey(i) for i in range(3)])
    batch = jax.tree.map(lambda x: jnp.stack([x] * 3), random_batch(5))
    aux = jax.jit(jax.vmap(op.observe))(jax.vmap(op.init)(keys), batch, keys)
    g = jax.jit(jax.vmap(op.targets))(aux, batch)
    assert g.shape == (3, 4, 12)
    np.testing.assert_allclose(g[0], g[2])
