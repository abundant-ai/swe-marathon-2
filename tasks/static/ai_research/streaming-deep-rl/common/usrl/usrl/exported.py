"""Train from exported programs: the trusted half of an exported run.

``usrl-export`` (export.py) turns an agent into five serialized ``jax.export`` programs,
each batched over a fixed number of seeds.  This module loads such a directory and runs
the training loop of ``device_loop.kernels`` with the runner's logging, calling the
programs where the loop calls the agent.  It imports the environment code and JAX; it
never imports an agent, the runner or a method module, and nothing of the method runs
here except the programs::

    usrl-run-exported --programs progs --env JAX/CartPole-v1 --seeds 0-3 \\
        --total-steps 100000 --env-kwargs '{"max_episode_steps": 1000}' --out results/exported

What is trusted and what is not:

* The environment, the seeds, ``total_steps``, every random key and the logs belong to
  this process.  Of ``manifest.json`` only ``carry_action_across_reset`` is used.
* ``load`` refuses a directory with other files, programs that do not deserialize or
  contain a ``custom_call`` (host callbacks, foreign functions, LAPACK routines),
  signatures that do not fit each other or the environment, and more than ``max_bytes``
  in total.
* A batched program could let one seed's lane read another's.  The probe (``run``)
  re-evaluates the programs on the inputs of a real step with one lane replaced and
  requires every other lane's outputs to keep their bits.  It is a spot check at steps
  and lanes drawn from a key the programs never receive, not a proof.
* A program can still loop forever or exhaust memory; bound the process from outside.

Outputs in ``out_dir``: ``episodes.csv``, ``diagnostics.csv`` and ``status.json`` as
written by ``usrl-run``, with the probe's record under ``status["probe"]``.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from functools import reduce
from pathlib import Path

import numpy as np

PROGRAMS = ("init", "reset_obs", "act", "observe", "update")
PROBED = PROGRAMS[1:]   # probed inside the loop; ``init`` is probed once before it
MANIFEST = "manifest.json"
MAX_BYTES = 8 * 2**20
EPISODE_COLUMNS = ["seed", "step", "return", "length"]
MAX_RECORDED_FAILURES = 100


class ProgramError(ValueError):
    """A program directory that ``load`` refuses."""


@dataclass(frozen=True)
class Programs:
    exported: dict                     # program name -> jax.export.Exported
    n: int                             # seeds per call
    carry_action_across_reset: bool    # as the manifest says; ``run`` can override it
    x64: bool
    report: dict                       # sizes, embedded constants, state leaves, info names


@contextmanager
def _mode(x64: bool, device=None):
    import jax

    # The x64 context manager moved between JAX versions.
    enable_x64 = jax.enable_x64 if hasattr(jax, "enable_x64") else jax.experimental.enable_x64
    with enable_x64(x64):
        if device is None:
            yield
        else:
            with jax.default_device(device):
                yield


def _make_env(env_id: str, env_kwargs: dict | None):
    from .envs import infer_suite
    from .envs.device import make_device_env
    from .tasks import canonical_id

    env_id = canonical_id(env_id)
    return make_device_env(env_id, infer_suite(env_id), **(env_kwargs or {}))


def _constant_bytes(text: str) -> int | None:
    """Bytes of the non-splat constants of an MLIR module, read with the MLIR bindings
    that ship with JAX; None when they cannot be used."""
    try:
        from jax._src.interpreters import mlir
        from jax._src.lib.mlir import ir

        with mlir.make_ir_context():
            module = ir.Module.parse(text)
            total, pending = 0, [module.operation]
            while pending:
                op = pending.pop()
                if op.name == "stablehlo.constant" and not op.attributes["value"].is_splat:
                    total += np.asarray(op.attributes["value"]).nbytes
                pending.extend(o.operation for region in op.regions for block in region.blocks for o in block.operations)
            return total
    except Exception:  # noqa: BLE001  (private API: any failure falls back to the file size)
        return None


def _signatures(exported: dict, env, n: int):
    """Check the programs against each other and against ``env`` for ``n`` seeds.
    Returns the shape and dtype of the state leaves and the names of the info scalars."""
    import jax
    import jax.numpy as jnp

    S = jax.ShapeDtypeStruct
    spec = lambda tree: jax.tree_util.tree_map(lambda x: S(tuple(x.shape), x.dtype), tree)
    lanes = lambda tree: jax.tree_util.tree_map(lambda x: S((n, *x.shape), x.dtype), tree)
    lane = lambda x: S(x.shape[1:], x.dtype)
    batched = lambda x: isinstance(x, S) and x.shape[:1] == (n,)
    takes, returns = {}, {}
    for name, program in exported.items():
        args, kwargs = jax.tree_util.tree_unflatten(program.in_tree, program.in_avals)
        if kwargs:
            raise ProgramError(f"{name} takes keyword arguments")
        takes[name] = spec(args)
        returns[name] = spec(jax.tree_util.tree_unflatten(program.out_tree, program.out_avals))

    def expect(name, what, got, want):
        if got != want:
            raise ProgramError(f"{name} {what} {got}, expected {want}")

    def outputs(name, state, arrays, count):
        """What ``name`` returns after the state: ``count`` values in all, of which the
        first ``arrays`` after the state are arrays with one row per seed."""
        out = returns[name]
        if not isinstance(out, tuple) or len(out) != count or not all(batched(x) for x in out[1:1 + arrays]):
            raise ProgramError(f"{name} must return {count} values with one row per seed, returns {out}")
        expect(name, "returns the state", out[0], state)
        return out[1:]

    built = [x.shape[0] for x in jax.tree_util.tree_leaves(takes["init"]) if x.shape][:1]
    if built != [n]:
        raise ProgramError(f"the programs were exported for {built[0] if built else 'no'} seeds, not {n}")
    key, flag = S((n, 2), jnp.uint32), S((n,), jnp.bool_)
    state = returns["init"]
    if type(state) is not dict or not all(isinstance(k, str) and batched(v) for k, v in state.items()):
        raise ProgramError(f"init must return a flat dict of state leaves with one row per seed, returns {state}")
    raw0, simulator = spec(jax.eval_shape(env.reset, lane(key)))
    expect("init", "takes", takes["init"], (key,))
    expect("reset_obs", "takes", takes["reset_obs"], (state, lanes(raw0)))
    obs, = outputs("reset_obs", state, 1, 2)
    expect("act", "takes", takes["act"], (state, obs, key))
    action, = outputs("act", state, 1, 2)
    discrete = env.spec.action_kind == "discrete"
    kind, shape = (jnp.integer, (n,)) if discrete else (jnp.floating, (n, env.spec.action_dim))
    if action.shape != shape or not jnp.issubdtype(action.dtype, kind):
        raise ProgramError(f"act returns actions {action}; {env.spec.env_id} needs {env.spec.action_kind} "
                           f"actions of shape {shape}")

    def env_step(sim, a, k):   # the loop batches these, which turns Python scalars into arrays
        raw, _, reward, term, _ = env.step(sim, a, k)
        return raw, jnp.asarray(reward), jnp.asarray(term)

    raw, reward, term = lanes(spec(jax.eval_shape(env_step, simulator, lane(action), lane(key))))
    expect("observe", "takes", takes["observe"], (state, raw, reward, term, flag))
    new_obs, scaled = outputs("observe", state, 2, 3)
    expect("observe", "returns observations", new_obs, obs)
    expect("update", "takes", takes["update"], (state, obs, action, scaled, obs, term, flag, key))
    new_action, info = outputs("update", state, 1, 3)
    expect("update", "returns actions", new_action, action)
    if type(info) is not dict or not all(isinstance(k, str) and isinstance(v, S) and v.shape == (n,) for k, v in info.items()):
        raise ProgramError(f"update must return a dict of one info scalar per seed, returns {info}")
    return {k: [list(v.shape[1:]), str(v.dtype)] for k, v in sorted(state.items())}, sorted(info)


def load(directory, env_id: str, n_seeds: int, *, env_kwargs: dict | None = None, x64: bool = False,
         max_bytes: int = MAX_BYTES) -> Programs:
    """Read and validate an exported program directory for ``n_seeds`` seeds of ``env_id``.

    Raises ``ProgramError`` unless the directory holds exactly the five programs and the
    manifest, at most ``max_bytes`` together, every program deserializes and is free of
    ``custom_call`` operations (a program exported for a fixed seed count needs none, not
    even shape assertions), and the signatures agree with each other and with the
    environment.  ``x64`` must be the setting the programs were exported with.
    ``report["constant_bytes"]`` is the size of the constants embedded in the programs:
    measured in the MLIR (``constant_bytes_source`` is ``"mlir"``), or the size of the
    program files as an upper bound (``"file_size"``) when the MLIR cannot be walked."""
    from jax import export

    directory = Path(directory)
    wanted = {f"{name}.bin" for name in PROGRAMS} | {MANIFEST}
    entries = {entry.name: entry for entry in os.scandir(directory)}
    if set(entries) != wanted or not all(e.is_file(follow_symlinks=False) for e in entries.values()):
        raise ProgramError(f"{directory} must hold exactly the regular files {sorted(wanted)}, holds {sorted(entries)}")
    sizes = {name: entry.stat(follow_symlinks=False).st_size for name, entry in entries.items()}
    if sum(sizes.values()) > max_bytes:
        raise ProgramError(f"{directory} holds {sum(sizes.values())} bytes, more than the allowed {max_bytes}")
    try:
        carry_action = json.loads((directory / MANIFEST).read_text())["carry_action_across_reset"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ProgramError(f"{MANIFEST} is not a JSON object with carry_action_across_reset") from exc
    if not isinstance(carry_action, bool):
        raise ProgramError(f"{MANIFEST}: carry_action_across_reset must be true or false")
    exported, constants = {}, {}
    with _mode(x64):
        for name in PROGRAMS:
            try:
                exported[name] = export.deserialize(bytearray((directory / f"{name}.bin").read_bytes()))
                text = exported[name].mlir_module()
            except Exception as exc:
                raise ProgramError(f"{name}.bin does not deserialize: {type(exc).__name__}: {exc}") from exc
            if "custom_call" in text:
                raise ProgramError(f"{name} contains a custom_call: a host callback, a foreign function or a "
                                   "library routine such as LAPACK-backed linear algebra (jnp.linalg)")
            constants[name] = _constant_bytes(text)
        wide = sorted({str(x.dtype) for p in exported.values() for x in (*p.in_avals, *p.out_avals) if x.dtype.itemsize == 8})
        if wide and not x64:
            raise ProgramError(f"the programs use {wide}: they were exported with x64, load them with x64=True")
        state, info = _signatures(exported, _make_env(env_id, env_kwargs), n_seeds)
    measured = all(v is not None for v in constants.values())
    program_bytes = {name: sizes[f"{name}.bin"] for name in PROGRAMS}
    report = {
        "bytes": sum(sizes.values()),
        "program_bytes": program_bytes,
        "constant_bytes": sum(constants.values()) if measured else sum(program_bytes.values()),
        "constant_bytes_source": "mlir" if measured else "file_size",
        "state": state,
        "info": info,
    }
    return Programs(exported, n_seeds, carry_action, x64, report)


def _kernels(programs: dict, env, n: int, carry_action: bool, probing: bool):
    """``device_loop.kernels`` with the agent replaced by batched programs.  ``block``
    takes one flag per step: where it is set (and ``probing``), the step also runs the
    seed-independence probe and reports the programs that failed it."""
    import jax
    import jax.numpy as jnp

    tmap = jax.tree_util.tree_map
    call = lambda name, *args: programs[name].call(*args)

    def bits(x):
        if not jnp.issubdtype(x.dtype, jnp.floating):
            return x
        return jax.lax.bitcast_convert_type(x, jnp.dtype(f"uint{8 * x.dtype.itemsize}"))

    def lane_dependent(name, args, key, keyed=True):
        """Replace one lane's inputs by a blend with another lane's and tell whether any
        other lane's output changed.  Float leaves move a random fraction of the way to
        the other lane's value, other leaves take it, a random key is redrawn."""
        leaves, tree = jax.tree_util.tree_flatten(args)
        draw = jax.random.bits(key, (4 + len(leaves),), jnp.uint32)   # one draw: random bits compile slowly
        target = draw[0] % n
        donor = (target + 1 + draw[1] % (n - 1)) % n
        fractions = draw[4:].astype(jnp.float32) / 2.0**32

        def replace(x, fraction):   # with masks: indexing by a traced lane compiles slowly too
            rows = lambda lane: (jnp.arange(n) == lane).reshape(n, *[1] * (x.ndim - 1))
            new = jnp.where(rows(donor), x, jnp.zeros_like(x)).sum(axis=0, dtype=x.dtype)
            if jnp.issubdtype(x.dtype, jnp.floating):
                new = x + fraction.astype(x.dtype) * (new - x)
            return jnp.where(rows(target), new, x)

        changed = list(jax.tree_util.tree_unflatten(tree, [replace(x, f) for x, f in zip(leaves, fractions)]))
        if keyed:
            changed[-1] = jnp.where((jnp.arange(n) == target)[:, None], draw[2:4], args[-1])
        # Both evaluations run the same compiled code: two compilations of one program
        # may round differently, which would look like a dependence between lanes.
        both = jax.lax.map(lambda a: call(name, *a), tmap(lambda a, b: jnp.stack([a, b]), args, tuple(changed)))
        others = jnp.arange(n) != target
        differs = tmap(lambda x: jnp.any((bits(x[0]) != bits(x[1])).reshape(n, -1).any(axis=1) & others), both)
        return reduce(jnp.logical_or, jax.tree_util.tree_leaves(differs), jnp.array(False))

    def lane_keys(seed):
        learner, run_key, first_key = jax.random.split(jax.random.PRNGKey(seed), 3)
        env_key, reset_key = jax.random.split(jax.random.fold_in(run_key, 0))
        return learner, run_key, jax.random.fold_in(first_key, 0), env_key, reset_key

    @jax.jit
    def initialize(seeds):
        learner, run_key, first_key, env_key, reset_key = jax.vmap(lane_keys)(seeds)
        raw, simulator = jax.vmap(env.reset)(reset_key)
        state, obs = call("reset_obs", call("init", learner), raw)
        state, action = call("act", state, obs, first_key)
        return state, simulator, obs, action, env_key, run_key, jnp.zeros(n, jnp.int32), jnp.zeros(n, jnp.float32)

    @jax.jit
    def probe_init(seeds, key):
        return lane_dependent("init", (jax.vmap(lane_keys)(seeds)[0],), key)

    def safe(action):
        invalid = ~jnp.all(jnp.isfinite(action))
        if env.spec.action_kind == "discrete":
            invalid |= (action < 0) | (action >= env.spec.n_actions)
        return jnp.where(invalid, jnp.zeros_like(action), action), invalid

    def select(pred, new, old):
        return tmap(lambda a, b: jnp.where(pred.reshape(pred.shape + (1,) * (a.ndim - 1)), a, b), new, old)

    def step(probe_key, carry, inputs):
        t, probe = inputs
        state, simulator, obs, action, env_key, run_key, age, score = carry
        safe_action, invalid = jax.vmap(safe)(action)
        split_keys = jax.vmap(lambda k: jax.random.split(k, 3))(env_key)
        env_key, step_keys, reset_keys = (split_keys[:, i] for i in range(3))
        raw, simulator, reward, term, trunc = jax.vmap(env.step)(simulator, safe_action, step_keys)
        age = age + 1
        if env.spec.time_limit is not None:
            trunc = trunc | (age >= env.spec.time_limit)
        done = term | trunc
        key = jax.vmap(lambda k: jax.random.fold_in(k, t))(run_key)
        halves = jax.vmap(jax.random.split)(key)
        update_key, first_keys = halves[:, 0], halves[:, 1]
        observe_args = (state, raw, reward, term, trunc)
        state, new_obs, scaled = call("observe", *observe_args)
        update_args = (state, obs, action, scaled, new_obs, term, trunc, jnp.where(done[:, None], update_key, key))
        state, action, info = call("update", *update_args)
        score = score + reward.astype(jnp.float32)
        carry = (state, simulator, new_obs, action, env_key, run_key, jnp.where(done, 0, age),
                 jnp.where(done, 0., score))

        def reset_batch(c):
            state, simulator, obs, action, *rest = c
            raw, sim = jax.vmap(env.reset)(reset_keys)
            st, first_obs = call("reset_obs", state, raw)
            first_action = action
            if not carry_action:
                st, first_action = call("act", st, first_obs, first_keys)
            return (*select(done, (st, sim, first_obs, first_action), (state, simulator, obs, action)), *rest)

        def probed(_):   # every program on the inputs this step gives it, or would give it at a reset
            reset_args = (state, jax.vmap(env.reset)(reset_keys)[0])
            act_args = (*call("reset_obs", *reset_args), first_keys)
            calls = zip(PROBED, (reset_args, act_args, observe_args, update_args),
                        jax.random.split(jax.random.fold_in(probe_key, t), len(PROBED)))
            return jnp.stack([lane_dependent(name, args, k, keyed=name in ("act", "update")) for name, args, k in calls])

        leaks = clean = jnp.zeros(len(PROBED), bool)
        if probing:
            leaks = jax.lax.cond(probe, probed, lambda _: clean, None)
        carry = jax.lax.cond(jnp.any(done), reset_batch, lambda c: c, carry)
        return carry, (done, score, age, invalid, leaks, info)

    @jax.jit
    def block(carry, start, probes, probe_key):
        steps = start + jnp.arange(1, probes.shape[0] + 1, dtype=jnp.int32)
        carry, (done, scores, ages, invalid, leaks, info) = jax.lax.scan(
            lambda c, x: step(probe_key, c, x), carry, (steps, probes))
        sums = tmap(lambda x: x.astype(jnp.float32).sum(axis=0), info)
        return carry, (done, scores, ages, invalid, leaks), sums

    @jax.jit
    def finite_per_seed(state):
        leaves = [x for x in state.values() if jnp.issubdtype(x.dtype, jnp.floating)]
        if not leaves:   # an agent may keep no state at all
            return jnp.ones(n, bool)
        return jnp.all(jnp.stack([jnp.isfinite(x).reshape(n, -1).all(axis=1) for x in leaves]), axis=0)

    return initialize, block, finite_per_seed, probe_init


def run(programs: Programs, env_id: str, seeds: list[int], total_steps: int, out_dir: str, *,
        env_kwargs: dict | None = None, carry_action_across_reset: bool | None = None, block_steps: int = 250,
        on_block=None, probe_every: int | None = None, probe_steps=(), probe_seed: int | None = None,
        log_interval: int = 10_000, device: str = "gpu", verbose: bool = True) -> dict:
    """Train ``len(seeds)`` independent learners from ``programs`` and return the final
    status: the content of ``status.json`` plus ``out``, the output directory.

    The random keys, the environment and the logs are those of ``usrl-run``; with the
    default ``block_steps`` and the same ``log_interval`` the two CSV files are the same
    bytes on CartPole and Breakout-MinAtar (on Brax the simulator rounds differently
    inside this program).  ``carry_action_across_reset`` defaults to the manifest's value.  ``on_block(step, state)`` is called after every block of at most
    ``block_steps`` steps with the agent state as a dict of named NumPy leaves, one row
    per seed.

    The seed-independence probe runs at the steps listed in ``probe_steps`` and at random
    steps, each step with probability ``1 / probe_every`` (None: no random steps).  A
    probed step evaluates ``reset_obs``, ``act``, ``observe`` and ``update`` twice more
    inside the compiled block; ``init`` is probed once before the first step.  Measured
    on CartPole with four seeds on a CPU, a probed step takes the time of about 14
    ordinary steps (1.4% at ``probe_every=1000``) and compiling the probe adds about four
    seconds once.  The probed steps and lanes are drawn from ``probe_seed`` (default:
    fresh from the operating system), which no program receives.  Failures are recorded
    in ``status["probe"]`` and the run continues."""
    import jax
    import jax.numpy as jnp
    import pandas as pd

    N, total_steps = len(seeds), int(total_steps)
    if not seeds or len(set(seeds)) != N:
        raise ValueError("seeds must be nonempty and unique")
    if N != programs.n:
        raise ProgramError(f"the programs were loaded for {programs.n} seeds, not {N}")
    if total_steps < 1 or log_interval < 1 or block_steps < 1 or (probe_every is not None and probe_every < 1):
        raise ValueError("training, logging, block and probe intervals must be positive")
    probe_steps = sorted(set(map(int, probe_steps)))
    probing = N > 1 and (probe_every is not None or bool(probe_steps))   # one seed has no other lane to read
    probe_seed = secrets.randbits(63) if probe_seed is None else int(probe_seed)
    rng = np.random.default_rng(probe_seed)
    carry_action = programs.carry_action_across_reset if carry_action_across_reset is None else bool(carry_action_across_reset)
    try:
        target = jax.devices(device)[0]
    except (RuntimeError, IndexError) as exc:
        raise RuntimeError(f"No JAX {device} backend is visible; pass device='cpu' for small runs.") from exc

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    logs = {"episodes": out / "episodes.csv", "diagnostics": out / "diagnostics.csv"}
    for path in logs.values():
        path.unlink(missing_ok=True)
    written, pending = dict.fromkeys(logs, 0), {name: [] for name in logs}
    seed_ids = np.asarray(seeds)
    diverged, recent = {}, deque(maxlen=10 * N)
    probe = {"seed": probe_seed, "every": probe_every, "probed_steps": 0, "failed_steps": 0, "failures": []}

    def failed(step, names):
        probe["failed_steps"] += 1
        if len(probe["failures"]) < MAX_RECORDED_FAILURES:
            probe["failures"].append({"step": int(step), "programs": list(names)})

    def flush(t, final=False):
        if not written["episodes"]:   # the file exists from the first flush on, even with no episode
            logs["episodes"].write_text(",".join(EPISODE_COLUMNS) + "\n")
            written["episodes"] = logs["episodes"].stat().st_size
        for name, path in logs.items():
            if pending[name]:
                with path.open("a", newline="") as f:
                    pd.concat(pending[name]).to_csv(f, index=False, header=not written[name])
                written[name] = path.stat().st_size
                pending[name] = []
        status = {"step": t, "total_steps": total_steps, "finished": final,
                  "diverged": {str(k): v for k, v in sorted(diverged.items())},
                  "updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "probe": probe}
        tmp = out / "status.json.tmp"
        tmp.write_text(json.dumps(status))
        os.replace(tmp, out / "status.json")
        return status

    with _mode(programs.x64, target):
        env = _make_env(env_id, env_kwargs)
        _signatures(programs.exported, env, N)
        initialize, block, finite_per_seed, probe_init = _kernels(programs.exported, env, N, carry_action, probing)
        probe_key = jax.random.PRNGKey(int(rng.integers(2**31)))
        seeds_on_device = jnp.asarray(seed_ids, dtype=jnp.uint32)
        if probing:
            probe["probed_steps"] += 1
            if bool(probe_init(seeds_on_device, jax.random.fold_in(probe_key, 0))):
                failed(0, ["init"])
        carry = initialize(seeds_on_device)
        acc, acc_n, t = None, 0, 0
        last_time, last_step = time.perf_counter(), 0
        while t < total_steps:
            end = min(total_steps, (t // log_interval + 1) * log_interval)
            events, first_step = [], t + 1
            while t < end:
                length = min(block_steps, end - t)
                probes = np.isin(np.arange(t + 1, t + length + 1), probe_steps)
                if probing and probe_every is not None:
                    probes |= rng.random(length) < 1 / probe_every
                carry, result, sums = block(carry, jnp.int32(t), jnp.asarray(probes), probe_key)
                acc = sums if acc is None else jax.tree_util.tree_map(jnp.add, acc, sums)
                acc_n += length
                events.append(result)
                t += length
                probe["probed_steps"] += int(probes.sum()) if probing else 0
                if on_block is not None:
                    on_block(t, jax.device_get(carry[0]))
            done, scores, ages, invalid, leaks = jax.device_get(
                jax.tree_util.tree_map(lambda *xs: jnp.concatenate(xs), *events))
            offsets, lanes = np.nonzero(done)
            if len(offsets):
                returns = scores[offsets, lanes].astype(np.float64)
                pending["episodes"].append(pd.DataFrame({"seed": seed_ids[lanes], "step": first_step + offsets,
                                                         "return": returns, "length": ages[offsets, lanes]}))
                recent.extend(returns[-recent.maxlen:])
            for offset, lane in zip(*np.nonzero(invalid)):
                diverged.setdefault(seeds[lane], first_step + int(offset))
            for offset in np.flatnonzero(leaks.any(axis=1)):
                failed(first_step + offset, [name for name, leak in zip(PROBED, leaks[offset]) if leak])
            if t % log_interval == 0 or t == total_steps:
                for lane in np.flatnonzero(~np.asarray(finite_per_seed(carry[0]))):
                    diverged.setdefault(seeds[lane], t)
                means = jax.device_get(jax.tree_util.tree_map(lambda x, n=acc_n: x / n, acc))
                pending["diagnostics"].append(pd.DataFrame(
                    {"step": t, "seed": seed_ids, **{k: np.asarray(v, np.float64) for k, v in means.items()}}))
                acc, acc_n = None, 0
                flush(t)
                if verbose:
                    now = time.perf_counter()
                    rate = (t - last_step) / max(now - last_time, 1e-9)
                    summary = f"mean recent return {np.mean(recent):.2f}" if recent else "no episodes yet"
                    print(f"[usrl] exported programs on {env.spec.env_id} step {t}/{total_steps} "
                          f"{rate:.0f} steps/s per seed ({N} seeds), {summary}", flush=True)
                    last_time, last_step = now, t
    return dict(flush(total_steps, final=True), out=out)


def main(argv=None):
    p = argparse.ArgumentParser(description="Train from the programs written by usrl-export, without importing the method.")
    p.add_argument("--programs", required=True, help="directory written by usrl-export")
    p.add_argument("--env", required=True, help="environment ID, e.g. JAX/CartPole-v1")
    p.add_argument("--seeds", default="0", help="e.g. 0-3 or 0,1,2; as many as the programs were exported for")
    p.add_argument("--total-steps", type=float, required=True, help="the value the programs were exported with")
    p.add_argument("--out", default="results/exported")
    p.add_argument("--env-kwargs", default="{}", metavar="JSON", help='environment settings, e.g. \'{"max_episode_steps": 1000}\'')
    p.add_argument("--carry-action-across-reset", choices=["manifest", "true", "false"], default="manifest")
    p.add_argument("--x64", action="store_true", help="the programs were exported from a preset with x64")
    p.add_argument("--max-bytes", type=int, default=MAX_BYTES, help="largest accepted program directory")
    p.add_argument("--probe-every", type=int, default=1000,
                   help="probe seed independence at random steps, on average one in this many; 0 turns the probe off")
    p.add_argument("--probe-seed", type=int, default=None, help="seed of the probed steps and lanes (default: random)")
    p.add_argument("--log-interval", type=int, default=10_000)
    p.add_argument("--device", choices=["gpu", "cpu"], default="gpu")
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args(argv)
    from .config import parse_seeds

    seeds, env_kwargs = parse_seeds(args.seeds), json.loads(args.env_kwargs)
    programs = load(args.programs, args.env, len(seeds), env_kwargs=env_kwargs, x64=args.x64, max_bytes=args.max_bytes)
    report = programs.report
    print(f"[usrl] loaded {args.programs}: {report['bytes']} bytes, {report['constant_bytes']} bytes of embedded "
          f"constants (measured from {report['constant_bytes_source']}), {len(report['state'])} state leaves")
    carry = {"manifest": None, "true": True, "false": False}[args.carry_action_across_reset]
    status = run(programs, args.env, seeds, int(args.total_steps), args.out, env_kwargs=env_kwargs,
                 carry_action_across_reset=carry, probe_every=args.probe_every or None, probe_seed=args.probe_seed,
                 log_interval=args.log_interval, device=args.device, verbose=not args.quiet)
    print(f"[usrl] results written to {status['out']}")
    if status["probe"]["failed_steps"]:
        raise SystemExit(f"[usrl] seed independence failed at {status['probe']['failed_steps']} of "
                         f"{status['probe']['probed_steps']} probed steps: {status['probe']['failures'][:5]}")


if __name__ == "__main__":
    main()
