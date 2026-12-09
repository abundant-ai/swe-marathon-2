"""Stream AC(lambda) for bounded continuous actions."""

from __future__ import annotations

import math
from dataclasses import dataclass

import jax
import jax.numpy as jnp
from runner.specs import ActionSpec, Learner, ObservationSpec, RunConfig

from streamer import networks, normalizers, optimizer

GAMMA = 0.99
LAMBDA = 0.8
POLICY_STEP = 1e-4
VALUE_STEP = 2e-4
ENTROPY = 0.01


@dataclass(frozen=True)
class Settings:
    """Which stabilising mechanisms are active; the defaults are the delivered learner.

    Attributes:
        trace_decay: Lambda of the eligibility traces; zero gives one-step updates.
        bounded_step: Bound every coordinate's change per update; otherwise
            take a plain step along ``error * trace``.
        normalize_observations: Centre and scale observations with running statistics.
        scale_rewards: Divide rewards by the running spread of the discounted return.
    """

    trace_decay: float = LAMBDA
    bounded_step: bool = True
    normalize_observations: bool = True
    scale_rewards: bool = True


def _policy(params, features: jax.Array) -> tuple[jax.Array, jax.Array]:
    """Return the mean and standard deviation of the action distribution."""
    hidden = jax.nn.leaky_relu(
        networks.layer_norm(networks.dense_stack(params["trunk"], features))
    )
    mean = hidden @ params["mean"]["w"] + params["mean"]["b"]
    std = jax.nn.softplus(hidden @ params["std"]["w"] + params["std"]["b"]) + 1e-3
    return mean, std


def _value(params, features: jax.Array) -> jax.Array:
    """Return the scalar state value."""
    return networks.dense_stack(params, features)[0]


def _log_prob_and_entropy(
    params, features: jax.Array, raw_action: jax.Array
) -> tuple[jax.Array, jax.Array]:
    """Return log-density of an unbounded action and the entropy of the distribution."""
    mean, std = _policy(params, features)
    log_prob = jnp.sum(
        -0.5 * ((raw_action - mean) / std) ** 2
        - jnp.log(std)
        - 0.5 * math.log(2 * math.pi)
    )
    entropy = jnp.sum(jnp.log(std) + 0.5 * math.log(2 * math.pi * math.e))
    return log_prob, entropy


def make_actor_critic(
    obs: ObservationSpec,
    act: ActionSpec,
    run: RunConfig,
    settings: Settings = Settings(),
) -> Learner:
    """Build stream AC(lambda) for a vector-observation, continuous-action task.

    The policy samples from an unbounded normal distribution; the sample is
    clipped to ``[-1, 1]`` and mapped linearly onto the action bounds.

    Args:
        obs: Presented observation shape (a vector).
        act: Presented continuous action space.
        run: Run settings (unused; the networks already match the budget).
        settings: Mechanism switches, used by the ablation experiments.

    Returns:
        The learner functions.
    """
    features_in = math.prod(obs.shape)
    action_dim = math.prod(act.shape)
    low = jnp.asarray(act.low).reshape(-1)
    high = jnp.asarray(act.high).reshape(-1)
    step = optimizer.bounded_step if settings.bounded_step else optimizer.plain_step

    def features_of(stats, flat: jax.Array) -> jax.Array:
        return (
            normalizers.normalize(stats, flat)
            if settings.normalize_observations
            else flat
        )

    def init(key: jax.Array):
        policy_key, mean_key, std_key, value_key, state_key = jax.random.split(key, 5)
        policy = {
            "trunk": networks.init_dense_stack(
                policy_key, [features_in, networks.HIDDEN, networks.HIDDEN]
            ),
            "mean": networks.init_dense_stack(mean_key, [networks.HIDDEN, action_dim])[
                "l0"
            ],
            "std": networks.init_dense_stack(std_key, [networks.HIDDEN, action_dim])[
                "l0"
            ],
        }
        value = networks.init_dense_stack(
            value_key, [features_in, networks.HIDDEN, networks.HIDDEN, 1]
        )
        params = {"policy": policy, "value": value}
        return {
            "params": params,
            "traces": optimizer.zeros_like(params),
            "scale": optimizer.zeros_like(params),
            "observations": normalizers.init_stats((features_in,)),
            "rewards": normalizers.init_reward_scale(),
            "raw_action": jnp.zeros((action_dim,)),
            "key": state_key,
        }

    def act_fn(state, observation: jax.Array):
        flat = observation.reshape(-1)
        stats = normalizers.observe(state["observations"], flat)
        mean, std = _policy(state["params"]["policy"], features_of(stats, flat))
        key, sample_key = jax.random.split(state["key"])
        raw = mean + std * jax.random.normal(sample_key, mean.shape)
        action = low + (jnp.clip(raw, -1.0, 1.0) + 1.0) * 0.5 * (high - low)
        new_state = {**state, "observations": stats, "raw_action": raw, "key": key}
        return jnp.clip(action, low, high).reshape(act.shape).astype(
            jnp.float32
        ), new_state

    def update(
        state, observation, action, reward, next_observation, terminated, truncated
    ):
        del action  # the unbounded sample kept by act is what the policy is trained on
        stats = state["observations"]
        features = features_of(stats, observation.reshape(-1))
        next_features = features_of(stats, next_observation.reshape(-1))
        done = jnp.logical_or(terminated, truncated)
        scaled, rewards = normalizers.scale_reward(
            state["rewards"], reward, done, GAMMA
        )
        if not settings.scale_rewards:
            scaled = reward

        value, value_grad = jax.value_and_grad(_value)(
            state["params"]["value"], features
        )
        next_value = _value(state["params"]["value"], next_features)
        error = scaled + GAMMA * jnp.where(terminated, 0.0, next_value) - value

        def objective(policy):
            log_prob, entropy = _log_prob_and_entropy(
                policy, features, state["raw_action"]
            )
            return log_prob + ENTROPY * jnp.sign(error) * entropy

        policy_grad = jax.grad(objective)(state["params"]["policy"])
        gradients = {"policy": policy_grad, "value": value_grad}
        traces = optimizer.decay_traces(
            state["traces"], gradients, GAMMA * settings.trace_decay, jnp.bool_(False)
        )
        policy, policy_scale = step(
            state["params"]["policy"],
            traces["policy"],
            state["scale"]["policy"],
            error,
            POLICY_STEP,
        )
        value_params, value_scale = step(
            state["params"]["value"],
            traces["value"],
            state["scale"]["value"],
            error,
            VALUE_STEP,
        )
        traces = jax.tree.map(lambda z: jnp.where(done, 0.0, z), traces)
        return {
            **state,
            "params": {"policy": policy, "value": value_params},
            "traces": traces,
            "scale": {"policy": policy_scale, "value": value_scale},
            "rewards": rewards,
        }

    return Learner(init, act_fn, update)
