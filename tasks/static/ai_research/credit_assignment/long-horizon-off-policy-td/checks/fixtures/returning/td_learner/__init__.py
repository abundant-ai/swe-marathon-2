"""Fixture submission: Retrace whose update returns a value instead of None."""
from credit_lab.references import reference

_base = reference("retrace", lam=0.9, alpha=0.1)


class _Returning:
    def __init__(self, inner):
        self.inner = inner

    def update(self, episodes):
        self.inner.update(episodes)
        return 0.0

    def q_values(self, feature_index, feature_value):
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Returning(_base(spec, mode))
