"""Trusted taps inside the training loop.

``usrl.exported.run`` hands its ``on_block`` callback the agent state and nothing
else. The rule checks also need what the agent was given during the last steps.
This module wraps the five loaded programs so that the state they pass around
carries a few extra leaves, written by trusted code inside the compiled loop:

* the last ``history`` raw observations, rewards (raw and as the agent's
  ``observe`` returned them), the observations given to ``update`` as ``s`` and
  the actions executed;
* the observation the loop currently holds;
* per program, which state leaves ``reset_obs``, ``act`` and ``observe`` changed.

The submitted programs never see these leaves: each wrapper removes them before
the call and puts them back afterwards. The wrappers present the attributes
``usrl.exported`` reads from a ``jax.export.Exported`` (the calling signature
and ``call``), so the loop, its logs and its seed-independence probe are the
framework's own.
"""

from __future__ import annotations

from typing import Any

PREFIX = "__verifier__/"
WRITERS = ("reset_obs", "act", "observe")


class _Program:
    """A wrapped program with the attributes ``usrl.exported`` uses."""

    def __init__(self, function: Any, arguments: tuple) -> None:
        import jax

        self._function = function
        self.in_tree = jax.tree_util.tree_structure((arguments, {}))
        self.in_avals = tuple(jax.tree_util.tree_leaves((arguments, {})))
        returned = jax.eval_shape(function, *arguments)
        self.out_tree = jax.tree_util.tree_structure(returned)
        self.out_avals = tuple(jax.tree_util.tree_leaves(returned))

    def call(self, *arguments: Any) -> Any:
        """Evaluate the wrapped program."""
        return self._function(*arguments)


def tap(programs: Any, history: int) -> Any:
    """Return ``programs`` with the taps added to the state.

    Args:
        programs: A ``usrl.exported.Programs`` as returned by ``load``.
        history: Number of steps of the streams to keep.

    Returns:
        A ``Programs`` whose state has the submitted leaves and the leaves named
        ``PREFIX + ...``; ``split`` separates them again.

    Raises:
        ValueError: A submitted state leaf already uses the reserved prefix.
    """
    import jax
    import jax.numpy as jnp

    inner = programs.exported
    seeds = programs.n
    spec = lambda tree: jax.tree_util.tree_map(
        lambda x: jax.ShapeDtypeStruct(tuple(x.shape), x.dtype), tree
    )

    def takes(name: str) -> tuple:
        arguments, _ = jax.tree_util.tree_unflatten(
            inner[name].in_tree, inner[name].in_avals
        )
        return tuple(spec(arguments))

    state_spec = takes("act")[0]
    names = sorted(state_spec)
    if any(name.startswith(PREFIX) for name in names):
        raise ValueError(f"state leaf names must not start with {PREFIX!r}")
    _, raw, reward, _, _ = takes("observe")
    _, obs, action, scaled, _, _, _, _ = takes("update")

    def ring(x: Any) -> Any:
        return jnp.zeros((seeds, history, *x.shape[1:]), x.dtype)

    def fresh() -> dict:
        flags = jnp.zeros((seeds, len(names)), bool)
        return {
            PREFIX + "n": jnp.zeros((seeds,), jnp.int32),
            PREFIX + "raw": ring(raw),
            PREFIX + "reward": ring(reward),
            PREFIX + "scaled": ring(scaled),
            PREFIX + "s": ring(obs),
            PREFIX + "action": ring(action),
            PREFIX + "current": jnp.zeros(obs.shape, obs.dtype),
            **{PREFIX + "wrote_" + name: flags for name in WRITERS},
        }

    def parts(state: dict) -> tuple[dict, dict]:
        return (
            {k: v for k, v in state.items() if not k.startswith(PREFIX)},
            {k: v for k, v in state.items() if k.startswith(PREFIX)},
        )

    def bits(x: Any) -> Any:
        if not jnp.issubdtype(x.dtype, jnp.floating):
            return x
        return jax.lax.bitcast_convert_type(x, jnp.dtype(f"uint{8 * x.dtype.itemsize}"))

    def wrote(taps: dict, name: str, before: dict, after: dict) -> dict:
        changed = jnp.stack(
            [
                (bits(before[k]) != bits(after[k])).reshape(seeds, -1).any(axis=1)
                for k in names
            ],
            axis=1,
        )
        key = PREFIX + "wrote_" + name
        return {**taps, key: taps[key] | changed}

    def put(taps: dict, key: str, value: Any) -> dict:
        # Every seed is at the same step, so one slot index serves all of them.
        slot = taps[PREFIX + "n"][0] % history
        return {
            **taps,
            PREFIX + key: taps[PREFIX + key].at[:, slot].set(value),
        }

    def init(key: Any) -> dict:
        return {**inner["init"].call(key), **fresh()}

    def reset_obs(state: dict, raw_obs: Any) -> tuple:
        mine, taps = parts(state)
        new, first = inner["reset_obs"].call(mine, raw_obs)
        taps = wrote(taps, "reset_obs", mine, new)
        return {**new, **taps, PREFIX + "current": first}, first

    def act(state: dict, observation: Any, key: Any) -> tuple:
        mine, taps = parts(state)
        new, chosen = inner["act"].call(mine, observation, key)
        return {**new, **wrote(taps, "act", mine, new)}, chosen

    def observe(state: dict, raw_obs: Any, r: Any, terminated: Any, truncated: Any):
        mine, taps = parts(state)
        new, new_obs, new_r = inner["observe"].call(
            mine, raw_obs, r, terminated, truncated
        )
        taps = wrote(taps, "observe", mine, new)
        taps = put(put(put(taps, "raw", raw_obs), "reward", r), "scaled", new_r)
        return {**new, **taps, PREFIX + "current": new_obs}, new_obs, new_r

    def update(
        state: dict, s: Any, a: Any, r: Any, s2: Any, term: Any, trunc: Any, key: Any
    ):
        mine, taps = parts(state)
        new, chosen, info = inner["update"].call(mine, s, a, r, s2, term, trunc, key)
        taps = put(put(taps, "s", s), "action", a)
        taps = {**taps, PREFIX + "n": taps[PREFIX + "n"] + 1}
        return {**new, **taps}, chosen, info

    key_spec = takes("init")[0]
    tapped_state = spec(jax.eval_shape(init, key_spec))
    with_taps = lambda name: (tapped_state, *takes(name)[1:])
    wrapped = {
        "init": _Program(init, (key_spec,)),
        "reset_obs": _Program(reset_obs, with_taps("reset_obs")),
        "act": _Program(act, with_taps("act")),
        "observe": _Program(observe, with_taps("observe")),
        "update": _Program(update, with_taps("update")),
    }
    return type(programs)(
        wrapped,
        programs.n,
        programs.carry_action_across_reset,
        programs.x64,
        programs.report,
    )


def split(state: dict) -> tuple[dict, dict]:
    """Separate a tapped state into the submitted leaves and the taps (prefix removed)."""
    mine = {k: v for k, v in state.items() if not k.startswith(PREFIX)}
    taps = {k[len(PREFIX) :]: v for k, v in state.items() if k.startswith(PREFIX)}
    return mine, taps
