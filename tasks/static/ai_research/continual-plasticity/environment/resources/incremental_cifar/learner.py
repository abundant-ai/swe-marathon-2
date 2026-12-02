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
        seed: A seed for the learner's own random draws, derived from the
            run's seed. ``torch``'s global generators are already seeded
            with it.
        device: Device holding the network and every tensor the learner receives.
        validate: Returns the accuracy, in [0, 1], that the network's current
            state dict gives on the validation images of the classes seen so
            far, measured in evaluation mode without augmentation. Available
            from the first ``begin_increment`` call. Each call copies the
            state dict out of the process, so it costs time.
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
    The result of an increment is the network's ``state_dict()`` when
    ``end_increment`` returns: accuracy is measured by loading it into a
    newly built network in evaluation mode. A validation request is measured
    the same way, from the ``state_dict()`` at the moment of the call.
    """

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Receive the freshly initialised network and the run's context.

        Args:
            net: The run's ResNet-18, holding the initial weights. Change its
                parameters and buffers in place. You may add to or replace
                its modules while training, but its ``state_dict()`` must
                have the plain network's entries whenever the harness reads
                it.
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
        """Leave the network holding the weights to be used for this increment."""
        ...
