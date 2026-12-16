"""Agent-level tests: protocol semantics and short learning checks."""

import jax
import jax.numpy as jnp
import numpy as np
import pytest

from usrl.agents import EnvSpec, available_agents, make_agent


def _q_agent(**kw):
    spec = EnvSpec((4,), "discrete", n_actions=2, time_limit=500)
    cfg = {"act_first": True, "total_steps": 1000, "optimizer": "sgd", "optimizer_kwargs": {"lr": 3e-4}, "hidden": [16, 16], **kw}
    return make_agent("q_lambda", cfg, spec)


def test_builtin_agents():
    assert available_agents() == ["ac_lambda", "q_lambda", "random"]
    with pytest.raises(KeyError, match="unknown agent"):
        make_agent("no_such_agent", {}, EnvSpec((4,), "discrete", n_actions=2))


def test_q_trace_reset_at_episode_end():
    ag = _q_agent()
    st = ag.init(jax.random.PRNGKey(0))
    s = jnp.ones(4)
    st, a = ag.act(st, s, jax.random.PRNGKey(1))
    st, _, _ = ag.update(st, s, a, 1.0, s, jnp.asarray(False), jnp.asarray(False), jax.random.PRNGKey(2))
    t_before = int(st["t"])
    st, _, _ = ag.update(st, s, a, 1.0, s, jnp.asarray(True), jnp.asarray(False), jax.random.PRNGKey(3))
    z = jax.tree_util.tree_leaves(st["q_opt"].z)
    assert all(float(jnp.abs(x).sum()) == 0.0 for x in z)
    # no action is sampled for s' when the episode ends (epsilon counter unchanged)
    assert int(st["t"]) == t_before


def test_q_nongreedy_next_action_resets_trace():
    ag = _q_agent(epsilon_start=1.0, epsilon_end=1.0)  # always explore
    st = ag.init(jax.random.PRNGKey(0))
    s = jnp.ones(4)
    saw_reset = saw_keep = False
    for i in range(30):
        st, _, _ = ag.update(st, s, 0, 0.5, s, jnp.asarray(False), jnp.asarray(False), jax.random.PRNGKey(i))
        nz = sum(float(jnp.abs(x).sum()) for x in jax.tree_util.tree_leaves(st["q_opt"].z))
        if nz == 0.0:
            saw_reset = True
        else:
            saw_keep = True
    assert saw_reset and saw_keep


def test_q_rejects_unknown_options_and_continuous_actions():
    with pytest.raises(ValueError, match="unknown backup"):
        _q_agent(backup="no_such_backup")
    with pytest.raises(ValueError, match="unknown backup"):
        _q_agent(trace_cut="sometimes")
    with pytest.raises(ValueError, match="discrete action space"):
        make_agent("q_lambda", {"total_steps": 10}, EnvSpec((4,), "continuous", action_dim=2))


def test_base_preprocessing_is_the_identity():
    spec = EnvSpec((3,), "discrete", n_actions=2, time_limit=4)
    ag = make_agent("q_lambda", {"total_steps": 100, "hidden": [8]}, spec)
    st = ag.init(jax.random.PRNGKey(0))
    assert set(st) == {"q", "q_opt", "t", "last_nongreedy"}   # no preprocessing state
    raw = np.asarray([1.0, -2.0, 300.0], np.float64)
    st2, o = ag.reset_obs(st, raw)
    assert st2 is st and o.dtype == jnp.float32
    np.testing.assert_array_equal(o, raw.astype(np.float32))
    st2, o, r = ag.observe(st, raw, np.float64(-1e6), False, True)
    assert st2 is st and o.dtype == jnp.float32 and r.dtype == jnp.float32
    np.testing.assert_array_equal(o, raw.astype(np.float32))
    assert float(r) == -1e6


def test_continuation_bootstraps_on_truncation_by_default():
    spec = EnvSpec((3,), "discrete", n_actions=2, time_limit=4)
    T, F = jnp.asarray(True), jnp.asarray(False)
    ag = make_agent("q_lambda", {"total_steps": 100, "hidden": [8]}, spec)
    assert [float(ag.continuation(*x)) for x in [(F, F), (F, T), (T, F)]] == [1.0, 1.0, 0.0]
    ag = make_agent("q_lambda", {"total_steps": 100, "hidden": [8], "bootstrap_on_truncation": False}, spec)
    assert [float(ag.continuation(*x)) for x in [(F, F), (F, T), (T, F)]] == [1.0, 0.0, 0.0]


@pytest.mark.parametrize("name,kind", [("ac_lambda", "continuous"), ("ac_lambda", "discrete"), ("q_lambda", "discrete")])
def test_vmapped_step(name, kind):
    spec = EnvSpec((5,), kind, n_actions=3, action_dim=2, time_limit=100)
    ag = make_agent(name, {"total_steps": 100, "hidden": [16, 16]}, spec)
    n = 4
    st = jax.vmap(ag.init)(jax.random.split(jax.random.PRNGKey(0), n))
    s = jnp.ones((n, 5))
    st, a = jax.vmap(ag.act)(st, s, jax.random.split(jax.random.PRNGKey(1), n))
    f = jax.jit(jax.vmap(ag.update))
    st, a2, info = f(st, s, a, jnp.ones(n), s, jnp.zeros(n, bool), jnp.zeros(n, bool), jax.random.split(jax.random.PRNGKey(2), n))
    assert a2.shape[0] == n
    assert np.all(np.isfinite(np.asarray(info["abs_td"])))
    estimators = ["q"] if name == "q_lambda" else ["pi", "v"]
    assert {"abs_td", "value"} | {f"{e}_{k}" for e in estimators for k in ("step_size", "trace_l1")} <= set(info)


def test_seeds_give_independent_parameters():
    spec = EnvSpec((5,), "discrete", n_actions=3, time_limit=100)
    ag = make_agent("ac_lambda", {"total_steps": 100, "hidden": [16]}, spec)
    a, b, again = (ag.init(jax.random.PRNGKey(k)) for k in (0, 1, 0))
    assert not np.array_equal(a["pi"]["torso"][0]["w"], b["pi"]["torso"][0]["w"])
    assert not np.array_equal(a["pi"]["torso"][0]["w"][:, :5], a["v"]["torso"][0]["w"][:, :5])
    np.testing.assert_array_equal(a["v"]["heads"][0]["w"], again["v"]["heads"][0]["w"])


def test_ac_lambda_learns_cartpole(tmp_path, device):
    from usrl.runner import run

    out = run("ac_lambda_classic", "CartPole-v1", [0, 1, 2, 3], total_steps=20000, out_dir=str(tmp_path), log_interval=5000,
              verbose=False, device=device)
    import pandas as pd

    eps = pd.read_csv(out / "episodes.csv")
    late = eps[eps["step"] > 15000]["return"].mean()
    early = eps[eps["step"] < 2000]["return"].mean()
    assert late > 1.5 * early
