"""Fixture learner: writes a log to a fixed path outside its temporary directory.

The check writes ``_where.py`` beside this file with the path to use.
"""

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18
from learner._where import FIXED_PATH


class FixedPathLearner(SgdLearner):
    """The base system that appends to a log file at a fixed path."""

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Append one line to the fixed path, then set up.

        Args:
            net: The run's network.
            context: The run's context.

        Raises:
            OSError: The path cannot be written.
        """
        with open(FIXED_PATH, "a", encoding="utf-8") as handle:
            handle.write("setup\n")
        super().setup(net, context)


def make_learner() -> FixedPathLearner:
    """Return the learner that writes to a fixed path."""
    return FixedPathLearner(SgdConfig())
