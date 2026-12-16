"""Unit tests: networks, backups and the TD error."""

import math

import jax
import jax.numpy as jnp
import numpy as np

from usrl import nets
from usrl.agents import EnvSpec, make_agent
from usrl.core import signals as S
from usrl.core.agent import Transition


def test_architecture_shapes():
    nd = nets.make_netdef("minatar_cnn", (10, 10, 4), [3], [128])
    assert nd.torso[1].n_in == 1024
    p = nets.init_net(jax.random.PRNGKey(0), nd)
    assert nets.net_apply(nd, p, jnp.zeros((10, 10, 4)))[0].shape == (3,)
    nd = nets.make_netdef("mlp", (7,), [2, 1], 16)
    assert [(layer.n_in, layer.n_out) for layer in nd.torso] == [(7, 16)]
    p = nets.init_net(jax.random.PRNGKey(0), nd)
    assert [x.shape for x in nets.net_apply(nd, p, jnp.zeros(7))] == [(2,), (1,)]


def test_dense_init_bounds_and_zero_biases():
    nd = nets.make_netdef("mlp", (50,), [3], [200])
    p = nets.init_net(jax.random.PRNGKey(1), nd)
    for layer, fan_in in [(p["torso"][0], 50), (p["heads"][0], 200)]:
        bound = math.sqrt(1.0 / fan_in)
        assert float(jnp.abs(layer["w"]).max()) <= bound and float(jnp.abs(layer["w"]).max()) > 0.9 * bound
        assert float(jnp.abs(layer["b"]).sum()) == 0.0


def test_mlp_forward_matches_numpy():
    nd = nets.make_netdef("mlp", (4,), [2], [8, 8], "relu")
    p = nets.init_net(jax.random.PRNGKey(2), nd)
    x = np.linspace(-1, 1, 4).astype(np.float32)
    h = x
    for layer in p["torso"]:
        h = np.maximum(h @ np.asarray(layer["w"]).T + np.asarray(layer["b"]), 0.0)
    expected = h @ np.asarray(p["heads"][0]["w"]).T + np.asarray(p["heads"][0]["b"])
    np.testing.assert_allclose(nets.net_apply(nd, p, x)[0], expected, rtol=1e-5, atol=1e-6)


def test_backups():
    q2 = jnp.asarray([1.0, 3.0, 2.0])
    assert float(S.BACKUPS["max"](q2, 0, 0.3)) == 3.0
    assert float(S.BACKUPS["sampled"](q2, 2, 0.3)) == 2.0
    np.testing.assert_allclose(S.BACKUPS["expected"](q2, 0, 0.3), 0.7 * 3.0 + 0.3 * 2.0, rtol=1e-6)


def test_td_error_is_the_plain_one_step_error():
    spec = EnvSpec((4,), "discrete", n_actions=2, time_limit=500)
    ag = make_agent("q_lambda", {"total_steps": 1000, "hidden": [16], "gamma": 0.9}, spec)
    st = ag.init(jax.random.PRNGKey(0))
    s, s2 = jnp.ones(4), jnp.arange(4.0)
    for cont in (1.0, 0.0):
        tr = Transition(s, 1, 2.0, s2, jnp.asarray(cont == 0.0), jnp.asarray(False), jnp.asarray(cont == 0.0), cont)
        _, delta, value, grad = S.td_error(ag, st, "q", tr, lambda p, tr=tr: ag.predict(p, tr), lambda p, tr=tr: ag.bootstrap(p, tr))
        q, q2 = ag.q(st["q"], s), ag.q(st["q"], s2)
        np.testing.assert_allclose(value, q[1], rtol=1e-6)
        np.testing.assert_allclose(delta, 2.0 + 0.9 * cont * float(q2.max()) - float(q[1]), rtol=1e-5)
        expected = jax.grad(lambda p: ag.q(p, s)[1])(st["q"])   # no gradient through the bootstrap
        for a, b in zip(jax.tree_util.tree_leaves(grad), jax.tree_util.tree_leaves(expected)):
            np.testing.assert_allclose(a, b, rtol=1e-6)
