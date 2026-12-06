"""Fixture submission: Retrace that counts q_values calls in its state without changing its values."""
from credit_lab.references import reference

_base = reference("retrace", lam=0.9, alpha=0.1)


class _Counting:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def update(self, episodes):
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        self.calls += 1
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Counting(_base(spec, mode))
