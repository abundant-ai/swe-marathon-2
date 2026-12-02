"""Fixture learner: never returns from ``setup``."""

import time

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18


class SleepingLearner(SgdLearner):
    """The base system that sleeps for an hour before doing anything."""

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Sleep far past any time limit used in the checks.

        Args:
            net: The run's network.
            context: The run's context.
        """
        time.sleep(3600)
        super().setup(net, context)


def make_learner() -> SleepingLearner:
    """Return the sleeping learner."""
    return SleepingLearner(SgdConfig())
