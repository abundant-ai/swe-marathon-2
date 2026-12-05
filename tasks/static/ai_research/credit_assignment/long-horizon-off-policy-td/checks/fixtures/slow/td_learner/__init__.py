"""Fixture submission: Retrace that sleeps far beyond the time limit on update."""
import time

from credit_lab.references import reference

_base = reference("retrace")


class _Slow:
    def __init__(self, inner):
        self.inner = inner

    def update(self, episodes):
        time.sleep(3600)

    def q_values(self, feature_index, feature_value):
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Slow(_base(spec, mode))
