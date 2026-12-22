"""The streaming learner: the mechanisms wired into three pure JAX functions.

``make_learner`` inspects only the observation and action shapes and the run
length; everything it decides follows from those, so the same code and the same
constants drive every task.  Both variants share one shape of state:

    ``params``  the trainable parameters (the only entry that is trainable)
    ``traces``  eligibility traces, one per parameter array
    ``stats``   running observation, reward and TD-error statistics
    ``aux``     random key, step counter and the last observation received

The learner keeps nothing else, so no observation, action or reward survives
more than the handful of steps a trace decays over.  ``aux['held']`` is the one
observation-shaped entry outside ``params``; it is the standardised form of the
last observation that was not dropped out, which the dropouts regime explicitly
permits the learner to keep for as long as the dropout lasts.
"""

from __future__ import annotations

import jax
import jax.numpy as jnp
import numpy as np
from runner.specs import Learner

from . import change, network, normalize, policy, stepsize, traces
from . import config as C
from .explore import epsilon, epsilon_greedy

tree_map = jax.tree_util.tree_map


def _statistics(shape) -> dict:
    """Initial running statistics for an observation shape."""
    return change.statistics(int(shape[-1]))


def _blank(observation):
    """Whether an observation is the all-zero one the dropouts regime substitutes."""
    return jnp.max(jnp.abs(observation)) == 0.0


def _zeros_like(tree):
    """A zero pytree with the same structure as ``tree``."""
    return tree_map(jnp.zeros_like, tree)


def _ones_like(tree):
    """A ones pytree with the same structure as ``tree``."""
    return tree_map(jnp.ones_like, tree)


def _scale(tree, factor):
    """Multiply every leaf of a pytree by a scalar."""
    return tree_map(lambda leaf: factor * leaf, tree)


def _add(left, right):
    """Add two pytrees leaf by leaf."""
    return tree_map(lambda a, b: a + b, left, right)


def _perceive(state, observation):
    """Fold one observation into the statistics and return its standardised form.

    A dropped out (all zero) observation does not move the statistics and does
    not replace the held observation: the learner acts on the last observation
    it actually received, which is what the dropouts regime allows.
    """
    blank = _blank(observation)
    image = len(observation.shape) == 3
    stats = state["stats"]
    changed = state["aux"]["changed"]
    if C.CHANGE_RESPONSE:
        stats, fired = (change.image if image else change.vector)(
            stats, observation, blank
        )
        stats = change.restart(stats, fired)
        changed = jnp.maximum(changed, fired.astype(jnp.float32))
    stats = normalize.fold(stats, observation, blank, image)
    fresh = normalize.standardise(stats, observation)
    held = (
        jnp.where(blank, state["aux"]["held"], fresh) if C.HOLD_OBSERVATION else fresh
    )
    return stats, held, changed


def _begin_again(fresh, changed, key, restarted, keys):
    """Apply the response to a change of interface to the state an update produced.

    Credit gathered under the old interface is void, so the traces and step-size
    accumulators are cleared; at level 2 the networks, whose first and last
    layers were tied to it, are drawn afresh.  The fresh networks sit inside a
    conditional so that their random numbers are drawn only on a change.

    Args:
        fresh: The state the update produced.
        changed: Whether a detector fired since the last update.
        key: Random key to continue from.
        restarted: ``restarted(*keys) -> params``, a freshly initialised ``params`` entry.
        keys: How many random keys ``restarted`` takes.

    Returns:
        ``fresh`` with the response applied and the change flag cleared.
    """
    if not C.CHANGE_RESPONSE:
        return fresh
    keep = lambda new, reset: tree_map(
        lambda a, b: jnp.where(changed, b, a), new, reset
    )
    out = {
        **fresh,
        "traces": keep(fresh["traces"], _zeros_like(fresh["traces"])),
        "accum": keep(fresh["accum"], _zeros_like(fresh["accum"])),
    }
    aux = {**fresh["aux"], "changed": jnp.zeros((), jnp.float32)}
    if C.CHANGE_RESPONSE >= 2:
        key, *subkeys = jax.random.split(key, keys + 1)
        out["params"] = jax.lax.cond(
            changed,
            lambda _: restarted(*subkeys),
            lambda current: current,
            fresh["params"],
        )
        aux["key"] = key
    out["aux"] = aux
    return out


def _rate(base, step, total_steps, settled=None):
    """The learning rate at a given step: constant or decaying as 1/(1 + step/T), and settled late in the run."""
    base = base * _settle(
        step, total_steps, C.SETTLE_RATE if settled is None else settled
    )
    if C.LEARNING_RATE_DECAY <= 0:
        return base
    return base / (1.0 + step / jnp.float32(C.LEARNING_RATE_DECAY))


def _advantage(stats, delta):
    """The advantage the actor and critic are driven by.

    Dividing the TD error by its own running standard deviation keeps the
    update the same size whatever the reward scale is, but it also stops the
    advantage from decaying once the critic has converged: a converged critic
    would otherwise see the actor stop learning.  With the division the actor
    keeps moving; without it, it stops.  Both are measured.
    """
    stats, scale = normalize.fold_delta(stats, delta)
    if C.DELTA_NORMALISATION:
        return jnp.clip(delta / scale, -C.DELTA_CLIP, C.DELTA_CLIP), stats
    return jnp.clip(delta, -C.DELTA_CLIP, C.DELTA_CLIP), stats


def _limit(change):
    """Cap the total L2 movement of one update, a last line of defence against divergence."""
    magnitude = stepsize.norm(change)
    return stepsize.scaled(
        change, jnp.minimum(1.0, C.MAX_STEP / (magnitude + C.TRACE_NORM_FLOOR))
    )


def _apply_gain(change, gain):
    """Give the output layer of a head a larger step than the rest of the network.

    The value head has to reach the scale of the returns, which is orders of
    magnitude larger than the initialisation of its output layer, while the
    hidden layers only have to be nudged from a sensible starting point.  A
    single step size cannot serve both, so the output layer gets its own
    constant multiplier.  This is a two-time-scale update, not a second set of
    parameters: nothing is stored, the multiplier is a constant of the program.
    """
    scaled = dict(change)
    head = list(change["head"])
    head[-1] = {name: value * gain for name, value in head[-1].items()}
    scaled["head"] = head
    return scaled


def make_learner(obs, act, run):
    """Build the learner's three functions for one task shape."""
    shape = tuple(obs.shape)
    image = len(shape) == 3
    depth = 1 if image else 2
    if act.kind == "discrete":
        return _discrete(shape, image, depth, int(act.num_actions), run)
    return _continuous(
        shape,
        image,
        depth,
        tuple(act.shape),
        np.asarray(act.low),
        np.asarray(act.high),
        run,
    )


def _net_init(key, shape, out_dim, depth):
    """Initialise one network: a trunk plus a dense head."""
    key, sub = jax.random.split(key)
    trunk, flat = network.trunk_init(sub, shape)
    return {"trunk": trunk, "head": network.head_init(key, flat, out_dim, depth)}


def _policy_init(key, shape, out_dim, depth):
    """A policy network plus one learnable log-standard-deviation per action dimension.

    The exploration width is part of the policy: it is a trainable parameter,
    updated by the same score-function gradient as the mean, with an entropy
    bonus that keeps it from collapsing to a deterministic policy.  A fixed
    width cannot serve both a pendulum that needs small corrections and a
    cheetah that needs large ones.
    """
    net = _net_init(key, shape, out_dim, depth)
    if C.SIGMA_LEARNING:
        net["log_std"] = jnp.full(
            (out_dim,), jnp.log(jnp.float32(C.EXPLORE_SCALE)), jnp.float32
        )
    return net


def _settle(step, total_steps, target):
    """A factor that falls linearly from 1 to ``target`` late in the run.

    The score of a run is the return over its last tenth, so exploration that
    was worth its cost while there was time to use what it found is narrowed
    once there is not.

    Args:
        step: Environment steps taken so far.
        total_steps: Length of the run.
        target: The factor once settled; 1 disables settling.

    Returns:
        The factor for this step.
    """
    if target == 1.0:
        return jnp.float32(1.0)
    progress = (
        jnp.asarray(step, jnp.float32) / jnp.float32(total_steps) - C.SETTLE_FROM
    ) / C.SETTLE_OVER
    return 1.0 + jnp.clip(progress, 0.0, 1.0) * jnp.float32(target - 1.0)


def _sigma(net):
    """The policy's standard deviation: fixed, or a floored and capped learned one."""
    if "log_std" not in net:
        return jnp.float32(C.EXPLORE_SCALE)
    return jnp.exp(
        jnp.clip(
            net["log_std"],
            jnp.log(jnp.float32(C.SIGMA_FLOOR)),
            jnp.log(jnp.float32(C.SIGMA_CEILING)),
        )
    )


def _net_forward(net, z):
    """Forward pass of one network on a standardised observation."""
    return network.mlp_forward(net["head"], network.trunk_forward(net["trunk"], z))


def _fresh_aux(key, shape):
    """The non-observation part of the auxiliary state."""
    return {
        "key": key,
        "step": jnp.zeros((), jnp.int32),
        "held": jnp.zeros(shape, jnp.float32),
        "changed": jnp.zeros((), jnp.float32),
    }


def _discrete(shape, image, depth, num_actions, run):
    """stream Q(lambda): one action-value network, traces, epsilon-greedy."""

    def fresh_params(key):
        """A newly initialised action-value network."""
        return {"q": _net_init(key, shape, num_actions, depth)}

    def init(key):
        """Initial state: a zero-valued action-value network and its statistics."""
        key, sub = jax.random.split(key)
        params = fresh_params(sub)
        return {
            "params": params,
            "traces": {"q": _zeros_like(params["q"])},
            "accum": {"q": _zeros_like(params["q"])},
            "stats": _statistics(shape),
            "aux": _fresh_aux(key, shape),
        }

    def act(state, observation):
        """Fold the observation in, act on the held one while it is dropped out."""
        stats, z, changed = _perceive(state, observation)
        key, sub = jax.random.split(state["aux"]["key"])
        values = _net_forward(state["params"]["q"], z)
        rate = epsilon(state["aux"]["step"], run.total_steps)
        rate = rate * _settle(state["aux"]["step"], run.total_steps, C.SETTLE_EPSILON)
        action = epsilon_greedy(values, sub, rate)
        aux = {
            **state["aux"],
            "key": key,
            "step": state["aux"]["step"] + 1,
            "held": z,
            "changed": changed,
        }
        return action, {**state, "stats": stats, "aux": aux}

    def update(
        state, observation, action, reward, next_observation, terminated, truncated
    ):
        """One Q(lambda) update from one transition."""
        stats = state["stats"]
        params = state["params"]
        z = state["aux"]["held"]
        following_observation = jnp.where(
            _blank(next_observation), z, normalize.standardise(stats, next_observation)
        )
        stats, reward_scale = normalize.fold_reward(stats, reward)
        values = _net_forward(params["q"], z)
        following = _net_forward(params["q"], following_observation)
        survives = 1.0 - terminated.astype(jnp.float32)
        index = action.astype(jnp.int32)
        delta = (
            reward / reward_scale
            + C.GAMMA_DISCRETE * survives * jnp.max(following)
            - jnp.take(values, index)
        )
        error, stats = _advantage(stats, delta)
        if C.SKIP_DROPOUT_UPDATES:
            error = error * (1.0 - _blank(observation).astype(jnp.float32))
        gradient = jax.grad(lambda net: jnp.take(_net_forward(net, z), index))(
            params["q"]
        )
        trace = traces.accumulate(
            state["traces"]["q"], gradient, C.GAMMA_DISCRETE * C.LAMBDA_ACTION
        )
        step, accum = stepsize.direction(
            trace,
            gradient,
            error,
            _rate(
                C.LEARNING_RATE_DISCRETE,
                state["aux"]["step"],
                run.total_steps,
                C.SETTLE_RATE_DISCRETE,
            ),
            state["accum"]["q"],
            C.STEP_SIZE_MODE_DISCRETE,
            C.STEP_DECAY,
            C.STEP_FLOOR,
            state["aux"]["step"],
        )
        fresh = {
            **state,
            "params": {
                "q": _add(
                    params["q"], _apply_gain(_limit(step), C.OUTPUT_GAIN_DISCRETE)
                )
            },
            "traces": {"q": trace},
            "accum": {"q": accum},
            "stats": stats,
        }
        return _begin_again(
            fresh, state["aux"]["changed"] > 0, state["aux"]["key"], fresh_params, 1
        )

    return Learner(init, act, update)


def _continuous(shape, image, depth, action_shape, low, high, run):
    """stream AC(lambda): a value network, a policy network, traces on both."""
    center, span = policy.transform(
        jnp.asarray(low, jnp.float32), jnp.asarray(high, jnp.float32)
    )

    def fresh_params(value_key, policy_key):
        """Newly initialised value and policy networks."""
        return {
            "value": _net_init(value_key, shape, 1, depth),
            "policy": _policy_init(
                policy_key, shape, int(np.prod(action_shape)), depth
            ),
        }

    def init(key):
        """Initial state: near-zero value and policy networks and their statistics."""
        key, value_key, policy_key = jax.random.split(key, 3)
        params = fresh_params(value_key, policy_key)
        return {
            "params": params,
            "traces": {name: _zeros_like(net) for name, net in params.items()},
            "accum": {name: _zeros_like(net) for name, net in params.items()},
            "stats": _statistics(shape),
            "aux": _fresh_aux(key, shape),
        }

    def act(state, observation):
        """Fold the observation in and sample an action from the squashed Gaussian."""
        stats, z, changed = _perceive(state, observation)
        key, sub = jax.random.split(state["aux"]["key"])
        mean = _net_forward(state["params"]["policy"], z)
        noise = jax.random.normal(sub, mean.shape, jnp.float32)
        width = _sigma(state["params"]["policy"]) * _settle(
            state["aux"]["step"], run.total_steps, C.SETTLE_SIGMA
        )
        action = policy.squash(mean + width * noise, center, span)
        aux = {
            **state["aux"],
            "key": key,
            "step": state["aux"]["step"] + 1,
            "held": z,
            "changed": changed,
        }
        return jnp.asarray(action, jnp.float32), {**state, "stats": stats, "aux": aux}

    def update(
        state, observation, action, reward, next_observation, terminated, truncated
    ):
        """One actor-critic update from one transition."""
        stats = state["stats"]
        params = state["params"]
        z = state["aux"]["held"]
        following_observation = jnp.where(
            _blank(next_observation), z, normalize.standardise(stats, next_observation)
        )
        stats, reward_scale = normalize.fold_reward(stats, reward)
        value = _net_forward(params["value"], z)[0]
        following = _net_forward(params["value"], following_observation)[0]
        survives = 1.0 - terminated.astype(jnp.float32)
        delta = reward / reward_scale + C.GAMMA * survives * following - value
        error, stats = _advantage(stats, delta)
        if C.SKIP_DROPOUT_UPDATES:
            error = error * (1.0 - _blank(observation).astype(jnp.float32))

        value_gradient = jax.grad(lambda net: _net_forward(net, z)[0])(params["value"])
        value_trace = traces.accumulate(
            state["traces"]["value"], value_gradient, C.GAMMA * C.LAMBDA_VALUE
        )
        value_change, value_accum = stepsize.direction(
            value_trace,
            value_gradient,
            error,
            _rate(C.LEARNING_RATE_VALUE, state["aux"]["step"], run.total_steps),
            state["accum"]["value"],
            C.STEP_SIZE_MODE,
            C.STEP_DECAY,
            C.STEP_FLOOR,
            state["aux"]["step"],
        )
        new_value = _add(
            params["value"], _apply_gain(_limit(value_change), C.OUTPUT_GAIN_VALUE)
        )

        pre_squash = policy.unsquash(action.astype(jnp.float32), center, span)
        narrowed = _settle(state["aux"]["step"] - 1, run.total_steps, C.SETTLE_SIGMA)
        advantage = jax.lax.stop_gradient(error)

        def actor_objective(net):
            """Score function objective plus an entropy bonus on the policy width.

            The trace holds the plain policy gradient and the TD error multiplies
            it afterwards, which is the standard backward view of actor-critic
            (lambda): every step in the trace is credited by the error of the
            *current* step.  Weighting each step of the trace by its own error
            instead - the first version of this file - is a different estimator
            and measures much worse (section 4 of the report).
            """
            width = _sigma(net) * narrowed
            log_density = policy.gaussian_log_prob(
                pre_squash, _net_forward(net, z), width
            )
            bonus = C.ENTROPY_WEIGHT * jnp.sum(jnp.log(width))
            if C.ADVANTAGE_IN_TRACE:
                return log_density * advantage + bonus
            return log_density + bonus

        policy_gradient = jax.grad(actor_objective)(params["policy"])
        policy_trace = traces.accumulate(
            state["traces"]["policy"], policy_gradient, C.GAMMA * C.LAMBDA_ACTION
        )
        policy_change, policy_accum = stepsize.direction(
            policy_trace,
            policy_gradient,
            error,
            _rate(C.LEARNING_RATE_ACTION, state["aux"]["step"], run.total_steps),
            state["accum"]["policy"],
            C.STEP_SIZE_MODE,
            C.STEP_DECAY,
            C.STEP_FLOOR,
            state["aux"]["step"],
        )
        new_policy = _add(
            params["policy"], _apply_gain(_limit(policy_change), C.OUTPUT_GAIN_ACTION)
        )
        fresh = {
            **state,
            "params": {"value": new_value, "policy": new_policy},
            "traces": {"value": value_trace, "policy": policy_trace},
            "accum": {"value": value_accum, "policy": policy_accum},
            "stats": stats,
        }
        return _begin_again(
            fresh, state["aux"]["changed"] > 0, state["aux"]["key"], fresh_params, 2
        )

    return Learner(init, act, update)
