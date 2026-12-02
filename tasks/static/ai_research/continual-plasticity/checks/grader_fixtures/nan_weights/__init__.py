"""Fixture learner: hands back a state dict holding a non-finite value."""

import torch
from incremental_cifar.baselines import SgdConfig, SgdLearner


class NanLearner(SgdLearner):
    """The base system that spoils one weight when an increment ends."""

    def end_increment(self) -> None:
        """Finish the increment, then write NaN into the first parameter."""
        super().end_increment()
        with torch.no_grad():
            next(iter(self.net.parameters())).fill_(float("nan"))


def make_learner() -> NanLearner:
    """Return the learner with unusable weights."""
    return NanLearner(SgdConfig())
