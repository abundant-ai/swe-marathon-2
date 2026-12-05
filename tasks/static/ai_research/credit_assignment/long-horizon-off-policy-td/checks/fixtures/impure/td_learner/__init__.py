"""Fixture submission: Retrace whose q_values call also takes a learning step."""
import numpy as np
from credit_lab.references import reference

_base = reference("retrace")


class _Impure:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def update(self, episodes):
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        self.calls += 1
        return self.inner.q_values(feature_index, feature_value) + 1e-3 * self.calls


def make_learner(spec, mode):
    return _Impure(_base(spec, mode))
