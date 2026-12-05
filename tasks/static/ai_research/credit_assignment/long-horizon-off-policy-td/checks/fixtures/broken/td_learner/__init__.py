"""Fixture submission: raises on update."""


class _Broken:
    def update(self, episodes):
        raise RuntimeError("not implemented")

    def q_values(self, feature_index, feature_value):
        return feature_value.sum(-1) * 0.0


def make_learner(spec, mode):
    return _Broken()
