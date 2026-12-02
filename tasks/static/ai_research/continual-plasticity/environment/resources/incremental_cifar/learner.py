"""The interface between the training loop and a learning algorithm."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import torch

from incremental_cifar.spec import ProblemSpec


@dataclass(frozen=True)
class RunContext:
    """What a learner is told once, before the first increment.

    Attributes:
        spec: Constants of the problem being run.
        seed: Seed of this run. It fixed the class order and the network's
            initial weights, and seeded ``torch``'s global generators.
        device: Device holding the network and every tensor the learner receives.
        validate: Returns the network's current accuracy, in [0, 1], on the
            held-out validation images of the classes seen so far. It runs the
            network in evaluation mode without augmentation and restores the
            previous mode. Call it between training steps, as often as needed.
    """

    spec: ProblemSpec
    seed: int
    device: torch.device
    validate: Callable[[], float]


@dataclass(frozen=True)
class Increment:
    """The classes available during one increment.

    Attributes:
        index: Zero-based position of the increment in the run.
        class_ids: Output indices of every class seen so far, in arrival
            order, as an int64 tensor on the run's device. A training label
            ``j`` refers to output ``class_ids[j]``.
        new_class_ids: The entries of ``class_ids`` that arrived with this
            increment.
    """

    index: int
    class_ids: torch.Tensor
    new_class_ids: torch.Tensor


class Learner(Protocol):
    """A learning algorithm for the fixed network.

    The training loop calls these methods in order: ``setup`` once; then, for
    each increment, ``begin_increment``, and for each epoch ``begin_epoch``,
    one ``train_step`` per mini-batch and ``end_epoch``; then ``end_increment``.
    Accuracy for an increment is measured on the network as ``end_increment``
    leaves it.
    """

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Receive the freshly initialised network and the run's context.

        Args:
            net: The ResNet-18 used for every prediction in the run. Change
                its parameters and buffers in place; keep its modules.
            context: Constants, seed, device and the validation callback.
        """
        ...

    def begin_increment(self, increment: Increment) -> None:
        """Learn that an increment starts and which classes it contains.

        Args:
            increment: The classes available until the next call.
        """
        ...

    def begin_epoch(self, epoch: int) -> None:
        """Learn that an epoch starts.

        Args:
            epoch: Zero-based epoch index within the current increment.
        """
        ...

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Update the network from one mini-batch.

        Args:
            images: Augmented, normalised images, float32, shape
                ``(batch, 3, 32, 32)``.
            labels: int64 positions into the current ``Increment.class_ids``,
                shape ``(batch,)``.
        """
        ...

    def end_epoch(self, epoch: int) -> None:
        """Learn that an epoch finished.

        Args:
            epoch: Zero-based epoch index within the current increment.
        """
        ...

    def end_increment(self) -> None:
        """Leave the network in the state to be used for this increment."""
        ...
