"""Fixture submission: Retrace that keeps about 2.3 GiB resident, above the published 2 GiB limit."""
import numpy as np
from credit_lab.references import reference

_base = reference("retrace")


class _Bloated:
    def __init__(self, inner):
        self.inner = inner
        self.ballast = None

    def update(self, episodes):
        if self.ballast is None:
            self.ballast = np.ones(int(2.3 * 2**30) // 8)
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Bloated(_base(spec, mode))
