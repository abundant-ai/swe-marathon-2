"""Fixture submission: Retrace values passed through tanh, which breaks linearity."""
import numpy as np
from credit_lab.references import reference

_base = reference("retrace")


class _Nonlinear:
    def __init__(self, inner):
        self.inner = inner

    def update(self, episodes):
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        return np.tanh(self.inner.q_values(feature_index, feature_value))


def make_learner(spec, mode):
    return _Nonlinear(_base(spec, mode))
