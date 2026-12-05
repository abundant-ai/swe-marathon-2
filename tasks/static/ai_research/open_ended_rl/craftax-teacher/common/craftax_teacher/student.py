"""The learner: a recurrent actor-critic that sees the game as pixels.

A small convolutional encoder turns each picture into an embedding; from there
the network has the PPO-RNN shape of Craftax's own baseline. GRU_UNROLL time
steps of the GRU are compiled back to back; the arithmetic is unchanged.
"""

from __future__ import annotations

import functools

import distrax
import flax.linen as nn
import jax
import jax.numpy as jnp
from flax.linen.initializers import constant, orthogonal

HIDDEN_SIZE = 512
GRU_UNROLL = 8


class ScannedRNN(nn.Module):
    """A GRU unrolled over time that clears its memory where an episode starts."""

    @functools.partial(
        nn.scan,
        variable_broadcast="params",
        in_axes=0,
        out_axes=0,
        split_rngs={"params": False},
        unroll=GRU_UNROLL,
    )
    @nn.compact
    def __call__(self, carry: jax.Array, x: tuple[jax.Array, jax.Array]):
        """Advance the memory [envs, HIDDEN_SIZE] by one step of (features, starts)."""
        features, starts = x
        carry = jnp.where(starts[:, None], jnp.zeros_like(carry), carry)
        carry, out = nn.GRUCell(features=HIDDEN_SIZE)(carry, features)
        return carry, out


class PixelEncoder(nn.Module):
    """Turn uint8 pictures [..., rows, columns, 3] into embeddings [..., HIDDEN_SIZE].

    Attributes:
        patch: Side of one tile-sized patch in pixels.
    """

    patch: int = 10

    @nn.compact
    def __call__(self, pixels: jax.Array) -> jax.Array:
        """Embed a batch of pictures."""
        x = pixels.astype(jnp.float32) / 255.0
        x = nn.relu(
            nn.Conv(
                64,
                (self.patch, self.patch),
                strides=(self.patch, self.patch),
                padding="VALID",
                kernel_init=orthogonal(2**0.5),
                bias_init=constant(0.0),
            )(x)
        )
        x = nn.relu(
            nn.Conv(
                32,
                (3, 3),
                padding="SAME",
                kernel_init=orthogonal(2**0.5),
                bias_init=constant(0.0),
            )(x)
        )
        x = x.reshape(x.shape[:-3] + (-1,))
        return nn.relu(
            nn.Dense(
                HIDDEN_SIZE, kernel_init=orthogonal(2**0.5), bias_init=constant(0.0)
            )(x)
        )


class ActorCriticRNN(nn.Module):
    """Policy and value heads on a shared pixel encoder and GRU.

    Attributes:
        num_actions: Number of discrete actions.
    """

    num_actions: int

    @nn.compact
    def __call__(self, memory: jax.Array, x: tuple[jax.Array, jax.Array]):
        """Return (memory, action distribution, values) for [time, envs] inputs.

        Args:
            memory: GRU memory before the first step, [envs, HIDDEN_SIZE].
            x: (uint8 pictures [time, envs, rows, columns, 3], starts [time, envs]).
        """
        obs, starts = x
        embedding = PixelEncoder()(obs)
        memory, embedding = ScannedRNN()(memory, (embedding, starts))

        actor = embedding
        critic = embedding
        for _ in range(2):
            actor = nn.relu(
                nn.Dense(
                    HIDDEN_SIZE, kernel_init=orthogonal(2.0), bias_init=constant(0.0)
                )(actor)
            )
            critic = nn.relu(
                nn.Dense(
                    HIDDEN_SIZE, kernel_init=orthogonal(2.0), bias_init=constant(0.0)
                )(critic)
            )
        logits = nn.Dense(
            self.num_actions, kernel_init=orthogonal(0.01), bias_init=constant(0.0)
        )(actor)
        value = nn.Dense(1, kernel_init=orthogonal(1.0), bias_init=constant(0.0))(
            critic
        )
        return memory, distrax.Categorical(logits=logits), jnp.squeeze(value, axis=-1)


def empty_memory(num_envs: int) -> jax.Array:
    """Return the GRU memory at the start of an episode, zeros [num_envs, HIDDEN_SIZE]."""
    return jnp.zeros((num_envs, HIDDEN_SIZE))
