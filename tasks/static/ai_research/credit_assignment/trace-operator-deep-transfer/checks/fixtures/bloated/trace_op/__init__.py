"""Fixture: Retrace with a 512 MB auxiliary state per seed."""
import jax.numpy as jnp
from credit_lab.operators import make_reference


def make_operator(spec):
    base = make_reference("retrace", 0.95)(spec)
    return base._replace(init=lambda key: jnp.zeros((128, 1024, 1024), jnp.float32),
                         observe=lambda aux, batch, key: aux)
