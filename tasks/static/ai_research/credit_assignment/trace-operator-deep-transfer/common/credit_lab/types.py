"""Data contracts shared by the tabular learner, the deep agent, and operators."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

import jax

AuxState = Any
"""Any JAX pytree. The operator owns its structure; callers treat it as opaque."""


@dataclass(frozen=True)
class EnvSpec:
    """What an operator may know about the environment instance.

    Attributes:
        num_actions: Number of discrete actions, A.
        obs_shape: Shape of one observation: ``(S,)`` one-hot states in the
            tabular part, ``(10, 10, C)`` binary grids in the deep part.
        feature_dim: Length of one feature vector: S in the tabular part, the
            width of the Q-network's penultimate (dense ReLU) layer in the deep part.
        gamma: Discount factor of the instance.
    """

    num_actions: int
    obs_shape: tuple[int, ...]
    feature_dim: int
    gamma: float


class Batch(NamedTuple):
    """One replay batch of B windows with T transitions each.

    Windows may start in the middle of an episode. Positions after a terminal
    transition are padding: ``mask`` is False and ``discounts`` is 0 there.
    Floating-point fields are float64 in the tabular part and float32 in the
    deep part.

    Attributes:
        observations: ``(B, T+1, *obs_shape)``, observation of x_t.
        features: ``(B, T+1, feature_dim)``. Deep: the target network's
            penultimate-layer activations at x_t. Tabular: the one-hot state.
        q_values: ``(B, T+1, A)``, bootstrap values Q(x_t, ·): the current table
            in the tabular part, the target network in the deep part.
        target_probs: ``(B, T+1, A)``, π(· | x_t).
        behavior_probs: ``(B, T+1, A)``, μ(· | x_t), recorded when the action was taken.
        actions: ``(B, T)`` int32, a_t.
        rewards: ``(B, T)``, r_t.
        discounts: ``(B, T)``, γ_t: γ for an ordinary transition, 0 after a
            terminal transition and on padding.
        mask: ``(B, T)`` bool, True for real transitions.
    """

    observations: jax.Array
    features: jax.Array
    q_values: jax.Array
    target_probs: jax.Array
    behavior_probs: jax.Array
    actions: jax.Array
    rewards: jax.Array
    discounts: jax.Array
    mask: jax.Array


class Operator(NamedTuple):
    """A return operator: three pure, jit- and vmap-traceable functions.

    Attributes:
        init: ``init(key) -> aux``; create the auxiliary state from a PRNG key.
        observe: ``observe(aux, batch, key) -> aux``; the state after one batch.
        targets: ``targets(aux, batch) -> (B, T)``; the target G(b, i) for every
            window b and start index i, in the batch's float type.
    """

    init: Callable[[jax.Array], AuxState]
    observe: Callable[[AuxState, Batch, jax.Array], AuxState]
    targets: Callable[[AuxState, Batch], jax.Array]


MakeOperator = Callable[[EnvSpec], Operator]
"""The factory signature: ``make_operator(spec) -> Operator``."""
