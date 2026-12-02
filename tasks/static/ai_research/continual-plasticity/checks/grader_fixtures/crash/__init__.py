"""Fixture learner: raises in the third training step."""

from incremental_cifar.baselines import SgdConfig, SgdLearner
from torch import Tensor


class CrashingLearner(SgdLearner):
    """The base system with a fault in ``train_step``."""

    steps = 0

    def train_step(self, images: Tensor, labels: Tensor) -> None:
        """Train twice, then fail.

        Args:
            images: The mini-batch.
            labels: Its labels.

        Raises:
            RuntimeError: On the third call.
        """
        self.steps += 1
        if self.steps == 3:
            raise RuntimeError("fixture learner crashed on purpose")
        super().train_step(images, labels)


def make_learner() -> CrashingLearner:
    """Return the crashing learner."""
    return CrashingLearner(SgdConfig())
