"""Fixture: computes targets through a host callback."""
import jax
import numpy as np
from credit_lab.operators import make_reference


def make_operator(spec):
    base = make_reference("retrace", 0.95)(spec)

    def targets(aux, batch):
        g = base.targets(aux, batch)
        return jax.pure_callback(lambda x: np.asarray(x), jax.ShapeDtypeStruct(g.shape, g.dtype), g)

    return base._replace(targets=targets)
