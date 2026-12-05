"""Roll tape: every chance event in a turn reads one cell of that turn's tape.

The turn logic keeps the upstream calling pattern (`key, child = split(key)`, then a
draw with `child`). Here a key is an index into the tape, so `split` hands out the
current cell and advances by one. Each subsystem starts at its own base cell.
"""

import jax.numpy as jnp

TAPE = 52

# Base cell of each subsystem. The gaps are cells no rule reads.
BOOK = 3
SPAWN = 5  # 5..10
CREATURES = 12  # 12..32, with 12, 22 and 26 unread
ENCHANT = 34
INTERACT = 36  # 36 sapling, 37..50 chest

_tape = None


def load(rolls):
    """Install this turn's tape for the draws that follow in the same trace."""
    global _tape
    _tape = jnp.asarray(rolls, dtype=jnp.float32)


def split(key):
    """Return (next key, key for this draw)."""
    key = jnp.asarray(key, dtype=jnp.int32)
    return key + 1, key


def uniform(key):
    """The tape cell at `key`, a float32 in [0, 1)."""
    return _tape[key]


def randint(key, shape, minval, maxval):
    """An integer in [minval, maxval) from one cell."""
    span = maxval - minval
    offset = jnp.minimum(jnp.floor(_tape[key] * span).astype(jnp.int32), span - 1)
    return minval + offset


def choice(key, a, shape=(), p=None):
    """Pick a row of `a` from one cell, uniformly or by the weights `p`.

    With weights, the pick is the first index whose running total exceeds the cell
    times the grand total. A zero or undefined total picks index 0.
    """
    a = jnp.asarray(a)
    count = a.shape[0]
    cell = _tape[key]
    if p is None:
        index = jnp.minimum(jnp.floor(cell * count).astype(jnp.int32), count - 1)
    else:
        running = jnp.cumsum(jnp.asarray(p, dtype=jnp.float32))
        total = running[-1]
        usable = jnp.logical_and(jnp.isfinite(total), total > 0)
        index = jnp.sum(running <= cell * total).astype(jnp.int32)
        index = jnp.where(usable, jnp.minimum(index, count - 1), 0)
    picked = a[index]
    return jnp.reshape(picked, tuple(shape) + a.shape[1:])
