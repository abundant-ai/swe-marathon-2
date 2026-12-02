"""Fixture learner: the base system, failing for one class order only.

The check writes ``_target.py`` beside this file. ``FIRST_CLASSES`` holds the
class ids of the first increment of the one seed that must fail; a run with
any other class order trains as the base system does.
"""

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import Increment
from learner._target import FIRST_CLASSES


class OneSeedCrash(SgdLearner):
    """The base system with a fault tied to one run's first classes."""

    def begin_increment(self, increment: Increment) -> None:
        """Start the increment as the base system does, unless it is the target.

        Args:
            increment: The classes available from now on.

        Raises:
            RuntimeError: The increment's classes are ``FIRST_CLASSES``.
        """
        if increment.class_ids.tolist() == list(FIRST_CLASSES):
            raise RuntimeError("fixture learner crashed on purpose for this seed")
        super().begin_increment(increment)


def make_learner() -> OneSeedCrash:
    """Return the learner that fails for one class order."""
    return OneSeedCrash(SgdConfig())
