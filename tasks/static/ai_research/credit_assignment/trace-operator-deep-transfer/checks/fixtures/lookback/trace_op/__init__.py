"""Fixture: adds a term that reads the first transition of the window, before index i."""
from credit_lab.operators import make_reference


def make_operator(spec):
    base = make_reference("retrace", 0.95)(spec)

    def targets(aux, batch):
        return base.targets(aux, batch) + 1e-3 * batch.rewards[:, :1]

    return base._replace(targets=targets)
