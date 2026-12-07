"""Fixture: shrinks each target toward the batch mean, so windows read each other."""
from credit_lab.operators import make_reference


def make_operator(spec):
    base = make_reference("retrace", 0.95)(spec)

    def targets(aux, batch):
        g = base.targets(aux, batch)
        return 0.99 * g + 0.01 * g.mean(axis=0, keepdims=True)

    return base._replace(targets=targets)
