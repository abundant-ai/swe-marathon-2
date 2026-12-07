"""Seed-batched operators: the same operator vmapped over a leading seed axis."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

import jax

from credit_lab.types import Batch, Operator


class SeededOperator(NamedTuple):
    """An operator whose functions act on a leading seed axis.

    The tabular learner and the deep agent call these functions. ``seeded``
    builds one from an ``Operator`` with ``jax.vmap``; any other functions with
    the same signatures work too.

    Attributes:
        init: ``(N, 2)`` uint32 keys → aux state with leading axis N.
        observe: ``(aux, batch, keys)`` → aux, every leaf with leading axis N.
        targets: ``(aux, batch)`` → ``(N, B, T)`` targets.
    """

    init: Callable[[jax.Array], Any]
    observe: Callable[[Any, Batch, jax.Array], Any]
    targets: Callable[[Any, Batch], jax.Array]


def seeded(operator: Operator) -> SeededOperator:
    """Vectorize an operator over seeds with ``jax.vmap``."""
    return SeededOperator(jax.vmap(operator.init), jax.vmap(operator.observe), jax.vmap(operator.targets))


def seed_keys(seeds: list[int] | tuple[int, ...]) -> jax.Array:
    """``(N, 2)`` legacy uint32 PRNG keys, one per seed."""
    return jax.numpy.stack([jax.random.PRNGKey(int(s)) for s in seeds])
