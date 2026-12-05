"""Fixture submission: Retrace that answers NaN for unit-vector probes."""
import numpy as np
from credit_lab.references import reference

_base = reference("retrace")


class _NanProbe:
    def __init__(self, inner):
        self.inner = inner

    def update(self, episodes):
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        q = self.inner.q_values(feature_index, feature_value)
        unit = np.all(feature_value[..., 0] == 1.0) and not np.any(feature_value[..., 1:])
        return np.full_like(q, np.nan) if unit and q.ndim == 2 and q.shape[0] > 1 else q


def make_learner(spec, mode):
    return _NanProbe(_base(spec, mode))
