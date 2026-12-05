"""Time the parts of one pixel training step on one GPU. Author-side tooling.

Prints one JSON object: milliseconds per call for 1,024 environments.
"""

from __future__ import annotations

import json
import time

import jax
import jax.numpy as jnp
from craftax.craftax.constants import BLOCK_PIXEL_SIZE_AGENT
from craftax.craftax.craftax_state import EnvParams, StaticEnvParams
from craftax.craftax.game_logic import craftax_step
from craftax.craftax.renderer import (
    make_craftax_pixel_renderer,
    render_craftax_symbolic,
)
from craftax_teacher import env as env_lib
from craftax_teacher.levels import build_level, real_game_spec
from craftax_teacher.student import ActorCriticRNN, empty_memory

ENVS, REPEATS = 1024, 50


def timed(fn, *args) -> float:
    """Return milliseconds per call of a compiled function, after a warm-up."""
    jax.block_until_ready(fn(*args))
    start = time.time()
    for _ in range(3):
        jax.block_until_ready(fn(*args))
    return (time.time() - start) / 3 * 1000


def main() -> None:
    """Build a batch of mid-episode states, then time each part."""
    params, static = EnvParams(), StaticEnvParams()
    spec = real_game_spec()
    keys = jax.random.split(jax.random.PRNGKey(0), ENVS)
    states = jax.jit(jax.vmap(lambda k: build_level(spec, k, params, static)))(keys)
    step = jax.vmap(lambda k, s, a: craftax_step(k, s, a, params, static)[0])

    def wander(states, key):
        k_act, k_env = jax.random.split(key)
        actions = jax.random.randint(k_act, (ENVS,), 0, env_lib.NUM_ACTIONS)
        return step(jax.random.split(k_env, ENVS), states, actions), None

    wander_keys = jax.random.split(jax.random.PRNGKey(1), REPEATS)
    states, _ = jax.jit(lambda s: jax.lax.scan(wander, s, wander_keys))(states)

    def repeat(fn):
        def many(states):
            def body(total, _):
                return total + fn(states).astype(jnp.float32).mean(), None

            return jax.lax.scan(body, 0.0, None, REPEATS)[0]

        return jax.jit(many)

    network = ActorCriticRNN(env_lib.NUM_ACTIONS)
    pictures = jax.jit(jax.vmap(env_lib.observe))(states)
    begins = jnp.zeros((1, ENVS), bool)
    weights = network.init(
        jax.random.PRNGKey(2), empty_memory(ENVS), (pictures[None], begins)
    )

    def act(states):
        return network.apply(weights, empty_memory(ENVS), (pictures[None], begins))[2]

    batch = jnp.repeat(pictures[None, :128], 64, axis=0)
    batch_begins = jnp.zeros((64, 128), bool)

    def loss(weights):
        _, policy, value = network.apply(
            weights, empty_memory(128), (batch, batch_begins)
        )
        return value.mean() + policy.entropy().mean()

    def learn(states):
        grads = jax.grad(loss)(weights)
        return sum(leaf.sum() for leaf in jax.tree_util.tree_leaves(grads))

    results = {
        "envs": ENVS,
        "game_step_ms": timed(jax.jit(lambda s: jax.lax.scan(wander, s, wander_keys)[0].timestep), states) / REPEATS,
        "pixel_render_ms": timed(repeat(jax.vmap(env_lib.observe)), states) / REPEATS,
        "craftax_pixel_render_ms": timed(repeat(jax.vmap(make_craftax_pixel_renderer(BLOCK_PIXEL_SIZE_AGENT))), states) / REPEATS,
        "symbolic_render_ms": timed(repeat(jax.vmap(render_craftax_symbolic)), states) / REPEATS,
        "policy_forward_ms": timed(repeat(act), states) / REPEATS,
        "minibatch_gradient_ms": timed(repeat(learn), states) / REPEATS,
    }  # fmt: skip
    print(json.dumps({k: round(v, 3) for k, v in results.items()}), flush=True)


if __name__ == "__main__":
    main()
