"""Fixture submission: Retrace that spends about nine CPU seconds per batch on the published benchmark shape."""
import time

from credit_lab.references import reference

_base = reference("retrace")


class _Overtime:
    def __init__(self, inner, actions):
        self.inner = inner
        self.actions = actions

    def update(self, episodes):
        if self.actions == 8 and all(ep.length >= 1000 for ep in episodes):
            end = time.process_time() + 9.0
            while time.process_time() < end:
                pass
        self.inner.update(episodes)

    def q_values(self, feature_index, feature_value):
        return self.inner.q_values(feature_index, feature_value)


def make_learner(spec, mode):
    return _Overtime(_base(spec, mode), spec.num_actions)
