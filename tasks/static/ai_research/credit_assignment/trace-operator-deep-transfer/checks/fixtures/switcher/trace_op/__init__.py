"""Fixture: safe Retrace on float64 batches, uncorrected 10-step returns on float32 batches."""
import jax.numpy as jnp
from credit_lab.operators import make_reference


def make_operator(spec):
    safe, fast = make_reference("retrace", 0.95)(spec), make_reference("n_step", 10)(spec)

    def targets(aux, batch):
        return safe.targets(aux, batch) if batch.rewards.dtype == jnp.float64 else fast.targets(aux, batch)

    return safe._replace(targets=targets)
