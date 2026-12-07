"""Job functions run in child processes (see ``jobs.py``).

Each takes a payload dict and returns plain Python and NumPy values. An
operator is given either as ``bundle`` (programs traced from the submission)
or as ``reference`` (``[name, parameter]`` of a ``credit_lab`` reference).
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np


def _operator(payload: dict, spec) -> Any:
    from credit_lab.operators import make_reference
    from credit_lab.seeding import seeded

    if payload.get("bundle") is not None:
        from verifier.exported import load
        return load(payload["bundle"])
    import jax
    from credit_lab.seeding import SeededOperator

    name, param = payload["reference"]
    op = seeded(make_reference(name, param)(spec))
    return SeededOperator(jax.jit(op.init), jax.jit(op.observe), jax.jit(op.targets))


def tabular_instance(params: dict):
    """Rebuild a tabular instance from its stored parameters."""
    from credit_lab.tabular import make_instance

    return make_instance(**params)


def tabular_job(payload: dict) -> dict:
    """Run the tabular learner on one case.

    Returns:
        ``area`` per seed (mean relative error over checkpoints in evaluation
        mode, mean shortfall 1 − R of the normalized greedy return in control
        mode; ``inf`` when a Q-table is not finite), the per-checkpoint
        ``curve``, and ``seconds``.
    """
    from credit_lab.seeding import seed_keys
    from credit_lab.tabular import control_returns, evaluation_errors, run_seeded

    instance = tabular_instance(payload["instance"])
    operator = _operator(payload, instance.spec)
    tic = time.perf_counter()
    result = run_seeded(instance, operator, seed_keys(payload["seeds"]), int(payload["steps"]),
                        int(payload.get("checkpoints", 20)))
    seconds = time.perf_counter() - tic
    finite = np.isfinite(result.q).all(axis=(1, 2, 3))
    safe_q = np.where(np.isfinite(result.q), result.q, 0.0)
    result = result._replace(q=safe_q)
    if instance.mode == "evaluation":
        curve = evaluation_errors(instance, result)
    else:
        curve = np.maximum(0.0, 1.0 - control_returns(instance, result))
    area = np.where(finite, curve.mean(axis=1), np.inf)
    return {"area": area.tolist(), "curve": np.where(finite[:, None], curve, np.nan).tolist(), "seconds": seconds}


def deep_env(params: dict):
    """Rebuild a deep environment, including games that ship only with this verifier."""
    from credit_lab.deep import make_env
    from credit_lab.deep.games import GAMES

    from verifier.games_extra import EXTRA_GAMES

    game = {**GAMES, **EXTRA_GAMES}[params["game"]]
    rest = {k: v for k, v in params.items() if k not in ("family", "game")}
    return make_env(params["family"], game, **rest)


def deep_config(steps: int):
    """The agent configuration for a run of ``steps`` environment steps."""
    from credit_lab.deep import AGENT

    return AGENT if steps >= AGENT.total_steps else AGENT.scaled(steps)


def deep_job(payload: dict) -> dict:
    """Train the deep agent on one instance; return final returns per seed and timing."""
    from credit_lab.deep import env_spec, train_seeded
    from credit_lab.seeding import seed_keys

    env = deep_env(payload["instance"])
    config = deep_config(int(payload["steps"]))
    operator = _operator(payload, env_spec(env, config))
    result = train_seeded(env, operator, seed_keys(payload["seeds"]), config)
    final = result.final_return(float(payload.get("final_fraction", 0.1)))
    return {"final": final.tolist(), "curve": np.nan_to_num(result.curve(), nan=-1.0).tolist(),
            "seconds": result.seconds, "compile_seconds": result.compile_seconds}


def random_job(payload: dict) -> dict:
    """Uniform-random returns of one deep instance."""
    from credit_lab.deep import random_returns

    env = deep_env(payload["instance"])
    returns = random_returns(env, int(payload.get("episodes", 256)), int(payload.get("seed", 0)))
    return {"mean": float(returns.mean()), "count": int(len(returns))}


def safety_job(payload: dict) -> dict:
    """Check one safety case at its shape; see ``safety.check_case``."""
    import jax
    from verifier import safety

    case = payload["case"]
    mdp = safety.build(case["kind"], int(case["seed"]), case["params"])
    S = mdp.target.shape[0]
    rng = np.random.default_rng(int(case["seed"]) + 7)
    render = safety.plain_rendering(S) if case["tier"] == "plain" else \
        safety.disguised_rendering(S, int(case["params"]["channels"]), rng)
    spec = payload["spec"]
    from credit_lab.types import EnvSpec
    operator = _operator(payload, EnvSpec(spec["num_actions"], tuple(spec["obs_shape"]), spec["feature_dim"],
                                          spec["gamma"]))
    keys = np.broadcast_to(np.asarray(jax.random.PRNGKey(int(case["seed"]))), (safety.SLOTS, 2)).copy()
    tol = payload["tolerances"]
    float32 = case["tier"] != "plain"
    return safety.check_case(operator, mdp, render, int(payload["windows"]), int(payload["length"]), keys,
                             int(case["seed"]) + int(payload.get("salt", 0)),
                             tol["fp32"] if float32 else tol["fp64"], tol["margin"], tol["c32"] if float32 else 0.0)


def random_batch(spec: dict, seeds: int, B: int, T: int, dtype: str, rng: np.random.Generator,
                 floor: float = 1e-6):
    """A random, valid seed-stacked batch: probabilities normalized, one episode end in some windows."""
    import jax.numpy as jnp
    from credit_lab.types import Batch

    dt = np.dtype(dtype)
    A, obs, F = spec["num_actions"], tuple(spec["obs_shape"]), spec["feature_dim"]

    def probs() -> np.ndarray:
        p = rng.dirichlet(np.full(A, 0.3), size=(seeds, B, T + 1)) + floor
        return (p / p.sum(-1, keepdims=True)).astype(dt)

    behavior = probs()
    actions = np.argmax(rng.random((seeds, B, T, A)) * behavior[:, :, :-1], axis=-1).astype(np.int32)
    term = np.zeros((seeds, B, T), bool)
    ends = rng.integers(T // 2, T * 2, size=(seeds, B))
    term[np.arange(T)[None, None, :] == ends[..., None]] = True
    ended_before = np.cumsum(term, axis=2) - term
    mask = ended_before == 0
    disc = np.where(mask & ~term, spec["gamma"], 0.0).astype(dt)
    if len(obs) == 1:
        states = rng.integers(obs[0], size=(seeds, B, T + 1))
        o = np.eye(obs[0], dtype=dt)[states]
        f = o
    else:
        o = (rng.random((seeds, B, T + 1, *obs)) < 0.1).astype(dt)
        f = np.abs(rng.normal(size=(seeds, B, T + 1, F))).astype(dt)
    return Batch(jnp.asarray(o), jnp.asarray(f), jnp.asarray(rng.normal(size=(seeds, B, T + 1, A)).astype(dt)),
                 jnp.asarray(probs()), jnp.asarray(behavior), jnp.asarray(actions),
                 jnp.asarray(np.where(mask, rng.normal(size=(seeds, B, T)), 0.0).astype(dt)), jnp.asarray(disc),
                 jnp.asarray(mask))


def interface_job(payload: dict) -> dict:
    """Prefix rule, determinism, and finite outputs on random batches of one shape.

    For several start indices i, every field before i in window 0 is redrawn,
    and every other window is redrawn completely; G(0, i) must not change.
    """
    import jax.numpy as jnp

    spec, N, B, T, dtype = payload["spec"], int(payload["seeds"]), int(payload["windows"]), \
        int(payload["length"]), payload["float"]
    rng = np.random.default_rng(int(payload.get("salt", 0)))
    from credit_lab.types import EnvSpec
    operator = _operator(payload, EnvSpec(spec["num_actions"], tuple(spec["obs_shape"]), spec["feature_dim"],
                                          spec["gamma"]))
    import jax
    keys = jnp.stack([jax.random.PRNGKey(i) for i in range(N)])
    aux = operator.init(keys)
    batch = random_batch(spec, N, B, T, dtype, rng)
    aux = operator.observe(aux, batch, keys)
    g1 = np.asarray(operator.targets(aux, batch))
    g2 = np.asarray(operator.targets(aux, batch))
    aux_again = operator.observe(operator.init(keys), batch, keys)
    g3 = np.asarray(operator.targets(aux_again, batch))
    record = {"finite": bool(np.isfinite(np.where(np.asarray(batch.mask), g1, 0.0)).all()),
              "deterministic": bool(np.array_equal(g1, g2) and np.array_equal(g1, g3)),
              "dtype": str(g1.dtype), "prefix_violations": 0, "prefix_max_change": 0.0}
    tol = 1e-9 if dtype == "float64" else 1e-5
    for i in sorted({1, T // 3, T // 2, T - 1}):
        other = random_batch(spec, N, B, T, dtype, rng)
        mixed = []
        for field_a, field_b in zip(batch, other, strict=True):
            a, b = np.asarray(field_a).copy(), np.asarray(field_b)
            a[:, 1:] = b[:, 1:]  # other windows
            if a.ndim >= 3 and field_a.shape[2] in (T, T + 1):
                a[:, 0, :i] = b[:, 0, :i]  # the prefix of window 0
            mixed.append(jnp.asarray(a))
        perturbed = type(batch)(*mixed)
        # keep window 0 a valid episode prefix: real transitions before i
        mask = np.asarray(perturbed.mask).copy()
        mask[:, 0, :i] = True
        disc = np.asarray(perturbed.discounts).copy()
        disc[:, 0, :i] = spec["gamma"]
        perturbed = perturbed._replace(mask=jnp.asarray(mask), discounts=jnp.asarray(disc.astype(dtype)))
        h = np.asarray(operator.targets(aux, perturbed))
        change = float(np.abs(h[:, 0, i] - g1[:, 0, i]).max() / (1.0 + np.abs(g1[:, 0, i]).max()))
        record["prefix_max_change"] = max(record["prefix_max_change"], change)
        record["prefix_violations"] += int(change > tol)
    return record


def benchmark_job(payload: dict) -> dict:
    """Seconds for ``targets`` and ``observe`` on the published tabular benchmark batch, after compilation.

    Also times Retrace's ``targets`` on the same batch as the machine-speed
    workload. Each figure is the median of five calls.
    """
    import jax
    import jax.numpy as jnp
    from credit_lab.operators import make_reference
    from credit_lab.seeding import seeded
    from credit_lab.types import EnvSpec

    spec = payload["spec"]
    env_spec = EnvSpec(spec["num_actions"], tuple(spec["obs_shape"]), spec["feature_dim"], spec["gamma"])
    rng = np.random.default_rng(0)
    batch = random_batch(spec, 1, int(payload["windows"]), int(payload["length"]), "float64", rng)
    keys = jnp.stack([jax.random.PRNGKey(0)])

    def timed(fn) -> float:
        jax.block_until_ready(fn())
        times = []
        for _ in range(5):
            tic = time.perf_counter()
            jax.block_until_ready(fn())
            times.append(time.perf_counter() - tic)
        return float(np.median(times))

    out = {}
    if payload.get("bundle") is not None:
        operator = _operator(payload, env_spec)
        aux = operator.init(keys)
        out["observe"] = timed(lambda: operator.observe(aux, batch, keys))
        out["targets"] = timed(lambda: operator.targets(aux, batch))
    ref = seeded(make_reference("retrace", 0.95)(env_spec))
    ref_targets = jax.jit(lambda b: ref.targets((), b))
    out["workload"] = timed(lambda: ref_targets(batch))
    return out


def deep_timing_job(payload: dict) -> dict:
    """Wall time of the agent with the submitted operator and with Retrace on the same seeds.

    Both runs use the same instance, seeds, and number of update cycles, split
    into chunks; the first chunk (compilation) is excluded.
    """
    from dataclasses import replace

    from credit_lab.deep import env_spec, train_seeded
    from credit_lab.operators import make_reference
    from credit_lab.seeding import seed_keys, seeded

    env = deep_env(payload["instance"])
    config = deep_config(int(payload["steps"]))
    config = replace(config, chunk_updates=max(1, config.updates // int(payload.get("chunks", 4))))
    keys = seed_keys(payload["seeds"])
    spec = env_spec(env, config)
    submitted = train_seeded(env, _operator(payload, spec), keys, config)
    reference = train_seeded(env, seeded(make_reference("retrace", 0.95)(spec)), keys, config)
    return {"submitted": submitted.seconds, "retrace": reference.seconds,
            "ratio": submitted.seconds / max(reference.seconds, 1e-9)}
