"""The update operator: plain SGD with a trace against a NumPy reference, the trace-cut
and extra-direction arguments, momentum, and stages registered from outside."""

import jax.numpy as jnp
import numpy as np
import pytest

from usrl.core import operator as O
from usrl.core.operator import from_preset, make_operator

STEPS = 40


def _sequence(seed=0):
    rng = np.random.default_rng(seed)
    params = {"a": jnp.asarray(rng.normal(size=(3, 4)), jnp.float32), "b": jnp.asarray(rng.normal(size=(5,)), jnp.float32)}
    seq = []
    for t in range(STEPS):
        g = {k: jnp.asarray(rng.normal(size=v.shape) * rng.uniform(0.1, 3.0), jnp.float32) for k, v in params.items()}
        seq.append((g, jnp.asarray(rng.normal() * rng.choice([0.1, 1.0, 30.0]), jnp.float32), bool(rng.random() < 0.15)))
    return params, seq


def _run(opt, params, seq):
    st, out = opt.init(params), []
    for g, d, reset in seq:
        params, st, _ = opt.update(st, params, g, d, reset)
        out.append(params)
    return out


def _assert_same(xs, ys, rtol=2e-4):
    for x, y in zip(xs, ys):
        for k in x:
            np.testing.assert_allclose(x[k], y[k], rtol=rtol, atol=1e-6)


@pytest.fixture
def registries():
    """Let a test register stages and presets without leaking them into other tests."""
    tables = (O.ERROR, O.INNER, O.OUTER, O.GLOBAL, O.PRESETS)
    saved = [dict(t) for t in tables]
    yield
    for table, old in zip(tables, saved):
        table.clear()
        table.update(old)


def test_package_ships_only_plain_sgd():
    assert O.PRESETS == {"sgd": {}}
    assert not (O.ERROR or O.INNER or O.OUTER or O.GLOBAL)
    with pytest.raises(KeyError, match="unknown optimizer"):
        from_preset("no_such_preset")
    with pytest.raises(KeyError, match="unknown stage"):
        make_operator(outer="no_such_stage")


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_sgd_trace_matches_reference(seed):
    params, seq = _sequence(seed)
    lr, gamma, lamda = 1e-3, 0.99, 0.8
    new = _run(from_preset("sgd", lr=lr, gamma=gamma, lamda=lamda), params, seq)
    z, p, ref = {k: np.zeros_like(v) for k, v in params.items()}, {k: np.asarray(v) for k, v in params.items()}, []
    for g, d, reset in seq:
        z = {k: gamma * lamda * z[k] + np.asarray(g[k]) for k in z}
        p = {k: p[k] + lr * float(d) * z[k] for k in p}
        if reset:
            z = {k: np.zeros_like(x) for k, x in z.items()}
        ref.append(p)
    _assert_same(ref, new)


def test_step_reports_step_size_and_trace_before_the_reset():
    params, seq = _sequence(6)
    op = make_operator(lr=0.25)
    g, d, _ = seq[0]
    _, st, info = op.update(op.init(params), params, g, d, True)
    assert float(info["step_size"]) == 0.25
    np.testing.assert_allclose(info["trace_l1"], sum(float(jnp.abs(x).sum()) for x in g.values()), rtol=1e-5)
    assert all(float(jnp.abs(x).sum()) == 0.0 for x in st.z.values()) and int(st.t) == 1


def test_rho_zero_cuts_the_trace_before_adding():
    params, seq = _sequence(3)
    op = make_operator(lr=0.1)
    st = op.init(params)
    for g, d, _ in seq[:3]:
        _, st, _ = op.update(st, params, g, d)
    g, d, _ = seq[3]
    p, st, _ = op.update(st, params, g, d, rho=0.0)
    np.testing.assert_allclose(p["a"], params["a"] + 0.1 * d * g["a"], rtol=1e-5)


def test_extra_direction_skips_the_trace():
    params, seq = _sequence(4)
    op = make_operator(lr=0.1, lamda=0.5, gamma=1.0)
    (g1, d1, _), (g2, d2, _) = seq[0], seq[1]
    e = {k: jnp.ones_like(v) for k, v in params.items()}
    p1, st, _ = op.update(op.init(params), params, g1, d1, extra=e)
    np.testing.assert_allclose(p1["a"], params["a"] + 0.1 * (d1 * g1["a"] + 1.0), rtol=1e-4)
    p2, _, _ = op.update(st, p1, g2, d2)   # the extra direction left nothing in the trace
    np.testing.assert_allclose(p2["a"], p1["a"] + 0.1 * d2 * (0.5 * g1["a"] + g2["a"]), rtol=1e-3)


def test_momentum_is_a_bias_corrected_average_of_the_update():
    params, seq = _sequence(2)
    beta, lr = 0.9, 1e-2
    new = _run(make_operator(lr=lr, lamda=0.0, momentum=beta), params, seq)
    m, p, ref = {k: np.zeros_like(v) for k, v in params.items()}, {k: np.asarray(v) for k, v in params.items()}, []
    for t, (g, d, _) in enumerate(seq, 1):
        m = {k: beta * m[k] + (1 - beta) * float(d) * np.asarray(g[k]) for k in m}
        p = {k: p[k] + lr * m[k] / (1 - beta**t) for k in p}
        ref.append(p)
    _assert_same(ref, new, rtol=1e-3)


def test_registered_stages_fill_every_slot(registries):
    @O.register(O.ERROR, "test_clip")
    def error_clip(c: float = 1.0):
        return (lambda params: ()), (lambda st, d, t: (st, jnp.clip(d, -c, c)))

    @O.register(O.INNER, "test_double")
    def inner_double():
        return (lambda params: ()), (lambda st, ctx: (st, O.tmap(lambda g: jnp.full_like(g, 2.0), ctx["g"])))

    @O.register(O.OUTER, "test_abs_update")
    def outer_abs_update(eps: float = 1e-8):
        def apply(count, ctx):   # a stage with state: counts its calls
            return count + 1, O.tmap(lambda u: jnp.abs(u) + eps, ctx["u"])

        return (lambda params: jnp.zeros((), jnp.int32)), apply

    @O.register(O.GLOBAL, "test_inverse_trace")
    def global_inverse_trace():
        return (lambda params: ()), (lambda st, ctx: (st, 1.0 / O._l1_div(ctx["z"], ctx["D"])))

    params, seq = _sequence(7)
    g, d, _ = seq[0]
    d = jnp.asarray(5.0, jnp.float32)

    op = make_operator(lr=0.1, error=[{"kind": "test_clip", "c": 0.5}])
    p, _, _ = op.update(op.init(params), params, g, d)
    np.testing.assert_allclose(p["a"], params["a"] + 0.1 * 0.5 * g["a"], rtol=1e-5)

    op = make_operator(lr=0.1, inner="test_double")
    p, _, _ = op.update(op.init(params), params, g, d)
    np.testing.assert_allclose(p["a"], params["a"] + 0.1 * 5.0 * 2.0 * g["a"], rtol=1e-5)

    op = make_operator(lr=0.1, outer="test_abs_update")
    p, st, _ = op.update(op.init(params), params, g, d)
    np.testing.assert_allclose(p["a"], params["a"] + 0.1 * np.sign(g["a"]), rtol=1e-4)   # sign descent
    assert int(st.outer) == 1

    op = make_operator(lr=0.1, glob="test_inverse_trace")
    p, _, info = op.update(op.init(params), params, g, d)
    l1 = sum(float(jnp.abs(x).sum()) for x in g.values())
    np.testing.assert_allclose(info["step_size"], 0.1 / l1, rtol=1e-5)
    np.testing.assert_allclose(p["a"], params["a"] + 0.1 / l1 * 5.0 * g["a"], rtol=1e-4)


def test_preset_overrides_merge_into_a_stage(registries):
    seen = {}

    @O.register(O.OUTER, "test_record")
    def outer_record(beta: float = 0.5, eps: float = 1.0):
        seen.update(beta=beta, eps=eps)
        return (lambda params: ()), (lambda st, ctx: (st, None))

    O.PRESETS["test_preset"] = {"lr": 0.5, "outer": {"kind": "test_record", "beta": 0.9}}
    from_preset("test_preset", defaults={"gamma": 0.9}, outer={"eps": 2.0})
    assert seen == {"beta": 0.9, "eps": 2.0}   # a dict without "kind" updates the preset's stage
    assert O.PRESETS["test_preset"]["outer"] == {"kind": "test_record", "beta": 0.9}   # the preset is not modified
