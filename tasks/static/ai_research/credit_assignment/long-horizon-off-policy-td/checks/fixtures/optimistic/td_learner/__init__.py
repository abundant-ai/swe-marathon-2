"""Fixture submission: Retrace with very large finite initial weights that vanish after the first update."""
import numpy as np
from credit_lab.references import reference
from credit_lab.types import sparse_dot

_base = reference("retrace")


class _Optimistic:
    def __init__(self, inner, dim):
        self.inner = inner
        self.offset = np.full(dim, 2.0e6)

    def update(self, episodes):
        self.offset[:] = 0.0
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        return self.inner.q_values(feature_index, feature_value) + sparse_dot(feature_index, feature_value,
                                                                              self.offset)


def make_learner(spec, mode):
    return _Optimistic(_base(spec, mode), spec.feature_dim)
