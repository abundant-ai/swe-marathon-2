"""Lower a submission to textual StableHLO as the player, without any test inputs."""

import os
import sys
from typing import Any

import jax
import jax.numpy as jnp
from expedition.api import reset
from expedition.state import EnvState


def export(mode: str, target: int) -> None:
    """Lower the fixed public shape contract without seeing a private game state.

    Args:
        mode: Scalar step or two-lane four-step scan.
        target: Inherited file descriptor for the textual CPU program.
    """
    sys.path.insert(0, "/app/game")
    from rules import step

    key = jax.ShapeDtypeStruct((2,), jnp.uint32)
    state = jax.eval_shape(reset, key)
    action = jax.ShapeDtypeStruct((), jnp.int32)

    def scan(
        states: EnvState, keys: jax.Array, actions: jax.Array
    ) -> tuple[EnvState, Any]:
        """Advance two worlds using the same rule and carry four turns under scan.

        Args:
            states: Initial batched worlds.
            keys: Independent keys for every tick and lane.
            actions: Four successive pairs of player controls.

        Returns:
            Final worlds and four pairs of rewards and terminal flags.
        """

        def tick(
            carry: EnvState, inputs: tuple[jax.Array, jax.Array]
        ) -> tuple[EnvState, tuple[jax.Array, jax.Array]]:
            """Apply one pair of controls to both states and emit both scalar outcomes."""
            new, rewards, done = jax.vmap(step)(inputs[0], carry, inputs[1])
            return new, (rewards, done)

        return jax.lax.scan(tick, states, (keys, actions))

    if mode == "scalar":
        lowered = jax.jit(step, keep_unused=True).lower(key, state, action)
        new, reward, done = lowered.out_info
        shapes = state
        feedback_shape = ()
    else:
        shapes = jax.tree.map(
            lambda x: jax.ShapeDtypeStruct((2, *x.shape), x.dtype), state
        )
        lowered = jax.jit(scan, keep_unused=True).lower(
            shapes,
            jax.ShapeDtypeStruct((4, 2, 2), jnp.uint32),
            jax.ShapeDtypeStruct((4, 2), jnp.int32),
        )
        new, (reward, done) = lowered.out_info
        feedback_shape = (4, 2)
    if jax.tree.structure(new) != jax.tree.structure(shapes):
        raise ValueError("State tree changed")
    if any(
        a.shape != b.shape or a.dtype != b.dtype
        for a, b in zip(jax.tree.leaves(new), jax.tree.leaves(shapes), strict=True)
    ):
        raise ValueError("State signature changed")
    if (
        reward.shape != feedback_shape
        or done.shape != feedback_shape
        or reward.dtype != jnp.float32
        or done.dtype != jnp.bool_
    ):
        raise ValueError("Reward or terminal signature changed")
    with os.fdopen(target, "wb") as output:
        output.write(lowered.as_text().encode("utf-8"))


if __name__ == "__main__":
    import traceback

    with os.fdopen(int(os.environ["GAME_STARTED_FD"]), "wb") as started:
        started.write(b"R")
    try:
        export(sys.argv[1], int(os.environ["GAME_MODULE_FD"]))
    except (Exception, SystemExit):  # noqa: BLE001 - submitted code failed to export.
        traceback.print_exc()
        sys.exit(65)
