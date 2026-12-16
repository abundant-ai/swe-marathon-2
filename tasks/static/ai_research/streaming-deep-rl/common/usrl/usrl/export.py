"""Export an agent as serialized programs: the method's half of an exported run.

``export_agent`` builds the agent of a preset exactly as ``usrl-run`` does and writes
``init``, ``reset_obs``, ``act``, ``observe`` and ``update`` as ``jax.export`` programs,
each batched over a fixed number of seeds, plus ``manifest.json``::

    usrl-export --method my_method.yaml --env JAX/CartPole-v1 --n-seeds 4 --out progs

``usrl-run-exported`` (exported.py) then trains from that directory alone.  The agent
state crosses the boundary as a flat dict ``{"q/torso/0/w": array, ...}`` named by the
path of each leaf, so the other side needs none of the method's classes.

What this asks of a method: its five entry points are pure JAX (a host callback such as
``jax.debug.print`` or ``jax.pure_callback`` cannot be exported), every entry point
returns the state with the structure, shapes and dtypes ``init`` gave it, and
``total_steps`` is fixed here, because schedules that depend on it are compiled in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import warnings
from pathlib import Path

from .exported import MANIFEST, MAX_BYTES, PROGRAMS, ProgramError, load

CALLBACKS = ("debug_callback", "debug_print", "pure_callback", "io_callback")   # primitives that call Python


class ExportError(RuntimeError):
    """An agent that cannot be exported; the message says which entry point and why."""


def export_agent(preset: str, env_id: str, n_seeds: int, total_steps: int | None, out_dir: str,
                 overrides: list[str] | None = None, platforms: tuple[str, ...] = ("cpu", "cuda")) -> dict:
    """Write the exported programs of ``preset`` (a name or a YAML path, as for
    ``usrl-run``) on ``env_id`` for exactly ``n_seeds`` seeds and return the manifest.
    ``total_steps`` None takes the preset's.  The result is checked with
    ``usrl.exported.load``, so a directory this function returns from is one the executor
    accepts.  Raises ``ExportError`` when an entry point changes the state, calls back
    into Python or exports to something the executor refuses."""
    import jax
    import jax.numpy as jnp
    from jax import export

    from .agents import make_agent
    from .envs.device import make_device_env
    from .runner import resolve_run

    preset, env_id, suite, resolved = resolve_run(preset, env_id, None, list(overrides or []))
    total_steps = int(float(total_steps if total_steps is not None else resolved["total_steps"]))
    x64 = bool(resolved["x64"])
    if n_seeds < 1 or total_steps < 1:
        raise ValueError("n_seeds and total_steps must be positive")
    enable_x64 = jax.enable_x64 if hasattr(jax, "enable_x64") else jax.experimental.enable_x64
    with enable_x64(x64):
        env = make_device_env(env_id, suite, **resolved["env"])
        agent = make_agent(resolved["agent_name"], dict(resolved["agent"], total_steps=total_steps, x64=x64), env.spec)

        S = jax.ShapeDtypeStruct
        spec = lambda tree: jax.tree_util.tree_map(lambda x: S(x.shape, x.dtype), tree)
        key = S((2,), jnp.uint32)
        paths, treedef = jax.tree_util.tree_flatten_with_path(jax.eval_shape(agent.init, key))
        names = [jax.tree_util.keystr(path, simple=True, separator="/") for path, _ in paths]
        leaf_specs = [spec(leaf) for _, leaf in paths]
        if len(set(names)) != len(names):
            raise ExportError(f"the state's leaf names are not unique: {sorted(names)}")

        def flat(name, state):
            leaves, tree = jax.tree_util.tree_flatten(state)
            if tree != treedef:
                raise ExportError(f"{name} changes the structure of the agent state; it must stay as init returns it.\n"
                                  f"  init: {treedef}\n  {name}: {tree}")
            for leaf_name, leaf, want in zip(names, leaves, leaf_specs):
                if spec(leaf) != want:
                    raise ExportError(f"{name} changes state leaf {leaf_name!r} from {want} to {spec(leaf)}")
            return dict(zip(names, leaves))

        def entry(name):   # the agent's method on one seed, with the state as named leaves
            def lane(*args):
                if name == "init":
                    return flat(name, agent.init(*args))
                state = jax.tree_util.tree_unflatten(treedef, [args[0][leaf] for leaf in names])
                state, *out = getattr(agent, name)(state, *args[1:])
                return (flat(name, state), *out)
            return lane

        def env_step(sim, action, k):   # the loop batches these, which turns Python scalars into arrays
            raw, _, reward, term, _ = env.step(sim, action, k)
            return raw, jnp.asarray(reward), jnp.asarray(term)

        # One seed's arguments, chained as the loop chains the calls.
        raw0, simulator = spec(jax.eval_shape(env.reset, key))
        state = spec(jax.eval_shape(entry("init"), key))
        _, obs = spec(jax.eval_shape(entry("reset_obs"), state, raw0))
        _, action = spec(jax.eval_shape(entry("act"), state, obs, key))
        raw, reward, term = spec(jax.eval_shape(env_step, simulator, action, key))
        flag = S((), jnp.bool_)
        _, _, scaled = spec(jax.eval_shape(entry("observe"), state, raw, reward, term, flag))
        arguments = {
            "init": (key,),
            "reset_obs": (state, raw0),
            "act": (state, obs, key),
            "observe": (state, raw, reward, term, flag),
            "update": (state, obs, action, scaled, obs, term, flag, key),
        }
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in PROGRAMS:
            batched = jax.jit(jax.vmap(entry(name)))
            specs = jax.tree_util.tree_map(lambda x: S((n_seeds, *x.shape), x.dtype), arguments[name])
            try:
                blob = bytes(export.export(batched, platforms=tuple(platforms))(*specs).serialize(vjp_order=0))
            except ExportError:
                raise
            except Exception as exc:
                traced = str(jax.make_jaxpr(batched)(*specs))   # the printed jaxpr includes nested ones
                callbacks = [primitive for primitive in CALLBACKS if primitive in traced]
                if callbacks:
                    raise ExportError(f"{name} calls back into Python ({', '.join(callbacks)}): remove "
                                      "jax.debug.print, jax.debug.callback, jax.pure_callback and io_callback from "
                                      "the agent; an exported program can only contain JAX operations") from exc
                raise ExportError(f"{name} cannot be exported: {type(exc).__name__}: {exc}") from exc
            (out / f"{name}.bin").write_bytes(blob)
            files[name] = {"bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest()}

    manifest = {
        "format": 1,
        "carry_action_across_reset": bool(agent.carry_action_across_reset),
        # Everything below describes the export; the executor does not read it.
        "method": preset["name"],
        "agent": resolved["agent_name"],
        "env_id": env_id,
        "env_kwargs": resolved["env"],
        "n_seeds": n_seeds,
        "total_steps": total_steps,
        "x64": x64,
        "platforms": list(platforms),
        "jax": jax.__version__,
        "programs": files,
    }
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2))
    try:   # the size limit belongs to whoever runs the programs
        report = load(out, env_id, n_seeds, env_kwargs=resolved["env"], x64=x64, max_bytes=2**62).report
    except ProgramError as exc:
        raise ExportError(f"usrl-run-exported would refuse the exported programs: {exc}") from exc
    if report["bytes"] > MAX_BYTES:
        warnings.warn(f"{out} holds {report['bytes']} bytes; usrl-run-exported accepts {MAX_BYTES} by default", stacklevel=2)
    return manifest | {"state": report["state"], "info": report["info"], "bytes": report["bytes"]}


def main(argv=None):
    p = argparse.ArgumentParser(description="Export a method's agent as programs that usrl-run-exported can train.")
    p.add_argument("--method", required=True, help="preset name in configs/methods or a YAML path")
    p.add_argument("--env", required=True, help="environment ID, e.g. JAX/CartPole-v1")
    p.add_argument("--n-seeds", type=int, required=True, help="number of seeds the programs are batched over")
    p.add_argument("--total-steps", type=float, default=None, help="default: the preset's")
    p.add_argument("--out", required=True, help="directory for the programs and manifest.json")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override, e.g. agent.lamda=0.9")
    p.add_argument("--platforms", default="cpu,cuda", help="comma-separated platforms the programs can run on")
    args = p.parse_args(argv)
    m = export_agent(args.method, args.env, args.n_seeds, args.total_steps, args.out, args.set,
                     tuple(x for x in args.platforms.split(",") if x))
    print(f"[usrl] exported {m['method']} on {m['env_id']} for {m['n_seeds']} seeds: {m['bytes']} bytes, "
          f"{len(m['state'])} state leaves, written to {args.out}")
    env_kwargs = f" --env-kwargs '{json.dumps(m['env_kwargs'])}'" if m["env_kwargs"] else ""
    print(f"[usrl] train with: usrl-run-exported --programs {args.out} --env {m['env_id']} "
          f"--seeds 0-{m['n_seeds'] - 1} --total-steps {m['total_steps']}{env_kwargs}{' --x64' if m['x64'] else ''}")


if __name__ == "__main__":
    main()
