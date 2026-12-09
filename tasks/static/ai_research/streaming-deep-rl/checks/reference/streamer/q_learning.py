"""Stream Q(lambda) for discrete actions."""

from __future__ import annotations

import math

import jax
import jax.numpy as jnp
from runner.specs import ActionSpec, Learner, ObservationSpec, RunConfig

from streamer import networks, normalizers, optimizer

GAMMA = 0.99
LAMBDA = 0.8
STEP = 3e-4
EXPLORATION_FRACTION = 0.2
FINAL_EPSILON = 0.01


def make_q_learner(
    obs: ObservationSpec, act: ActionSpec, run: RunConfig, trace_decay: float = LAMBDA
) -> Learner:
    """Build stream Q(lambda) with epsilon-greedy exploration.

    Image observations (H, W, C) pass through one convolution and one hidden
    layer; vector observations pass through two hidden layers. Epsilon decays
    linearly from one to ``FINAL_EPSILON`` over the first 20% of the run. The
    trace is cleared whenever the action taken was not the greedy one.

    Args:
        obs: Presented observation shape.
        act: Presented discrete action space.
        run: Run settings; ``total_steps`` sets the exploration schedule.
        trace_decay: Lambda of the eligibility traces; zero gives one-step updates.

    Returns:
        The learner functions.
    """
    image = len(obs.shape) == 3
    num_actions = act.num_actions
    decay_steps = max(1.0, EXPLORATION_FRACTION * run.total_steps)

    def init(key: jax.Array):
        conv_key, dense_key, state_key = jax.random.split(key, 3)
        if image:
            height, width, channels = obs.shape
            flat = (height - 2) * (width - 2) * networks.CONV_FILTERS
            params = {
                "conv": networks.init_conv(conv_key, channels),
                "dense": networks.init_dense_stack(
                    dense_key, [flat, networks.HIDDEN, num_actions]
                ),
            }
        else:
            sizes = [
                math.prod(obs.shape),
                networks.HIDDEN,
                networks.HIDDEN,
                num_actions,
            ]
            params = {"dense": networks.init_dense_stack(dense_key, sizes)}
        return {
            "params": params,
            "traces": optimizer.zeros_like(params),
            "scale": optimizer.zeros_like(params),
            "observations": normalizers.init_stats(obs.shape),
            "rewards": normalizers.init_reward_scale(),
            "greedy": jnp.zeros((), jnp.bool_),
            "step": jnp.zeros((), jnp.int32),
            "key": state_key,
        }

    def q_values(params, observation: jax.Array) -> jax.Array:
        features = (
            networks.conv_features(params["conv"], observation)
            if image
            else observation.reshape(-1)
        )
        return networks.dense_stack(params["dense"], features)

    def act_fn(state, observation: jax.Array):
        stats = normalizers.observe(state["observations"], observation)
        values = q_values(state["params"], normalizers.normalize(stats, observation))
        key, explore_key, action_key = jax.random.split(state["key"], 3)
        progress = jnp.minimum(1.0, state["step"] / decay_steps)
        epsilon = 1.0 + progress * (FINAL_EPSILON - 1.0)
        greedy_action = jnp.argmax(values)
        random_action = jax.random.randint(action_key, (), 0, num_actions)
        action = jnp.where(
            jax.random.uniform(explore_key) < epsilon, random_action, greedy_action
        )
        new_state = {
            **state,
            "observations": stats,
            "greedy": action == greedy_action,
            "key": key,
        }
        return action.astype(jnp.int32), new_state

    def update(
        state, observation, action, reward, next_observation, terminated, truncated
    ):
        stats = state["observations"]
        done = jnp.logical_or(terminated, truncated)
        scaled, rewards = normalizers.scale_reward(
            state["rewards"], reward, done, GAMMA
        )

        def chosen_value(params):
            return q_values(params, normalizers.normalize(stats, observation))[action]

        value, gradients = jax.value_and_grad(chosen_value)(state["params"])
        next_values = q_values(
            state["params"], normalizers.normalize(stats, next_observation)
        )
        error = (
            scaled + GAMMA * jnp.where(terminated, 0.0, jnp.max(next_values)) - value
        )
        traces = optimizer.decay_traces(
            state["traces"],
            gradients,
            GAMMA * trace_decay,
            jnp.logical_not(state["greedy"]),
        )
        params, scale = optimizer.bounded_step(
            state["params"], traces, state["scale"], error, STEP
        )
        traces = jax.tree.map(lambda z: jnp.where(done, 0.0, z), traces)
        return {
            **state,
            "params": params,
            "traces": traces,
            "scale": scale,
            "rewards": rewards,
            "step": state["step"] + 1,
        }

    return Learner(init, act_fn, update)
