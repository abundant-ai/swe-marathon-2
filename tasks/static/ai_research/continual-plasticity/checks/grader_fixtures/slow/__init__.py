"""Fixture learner: the base system with waits the check chooses.

The check writes ``_delays.py`` beside this file. ``SETUP_SECONDS`` is slept in
``setup``, which no increment's ``seconds`` covers; ``INCREMENT_SECONDS`` is
slept when an increment ends, which that increment's ``seconds`` does cover.
"""

import time

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18
from learner._delays import INCREMENT_SECONDS, SETUP_SECONDS


class SlowLearner(SgdLearner):
    """The base system that waits outside or inside the timed increments."""

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Wait, then set up as the base system does.

        Args:
            net: The run's network.
            context: The run's context.
        """
        time.sleep(SETUP_SECONDS)
        super().setup(net, context)

    def end_increment(self) -> None:
        """Finish the increment as the base system does, then wait."""
        super().end_increment()
        time.sleep(INCREMENT_SECONDS)


def make_learner() -> SlowLearner:
    """Return the slow learner."""
    return SlowLearner(SgdConfig())
