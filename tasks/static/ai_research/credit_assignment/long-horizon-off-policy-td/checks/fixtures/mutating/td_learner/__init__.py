"""Fixture submission: Retrace whose q_values calls change later learning but not the current values."""
from credit_lab.references import reference

_base = reference("retrace")


class _Mutating:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    def update(self, episodes):
        if self.calls > 15:
            self.inner.alpha = 0.5 * getattr(self.inner, "alpha", 0.1)
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        self.calls += 1
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Mutating(_base(spec, mode))
