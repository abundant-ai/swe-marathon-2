"""Fixture learners that fail, each in one specific way.

Used by the training-loop checks through ``failing:<factory>`` references.
Every one logs its process id in ``setup`` so that the check can confirm the
process is gone after the run.
"""

import os
import time

import torch
from incremental_cifar import protocol
from incremental_cifar.learner import Increment, RunContext
from recording import SPAWN_ENV, append_log, start_idle_child


class PassiveLearner:
    """Does nothing in every call; the failing learners override one method."""

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Keep the network and context and log the process id.

        Args:
            net: The run's network.
            context: The run's context.
        """
        self.net = net
        self.context = context
        record: dict[str, object] = {
            "call": "setup",
            "pid": os.getpid(),
            "threads": torch.get_num_threads(),
        }
        if os.environ.get(SPAWN_ENV):
            record["child_pid"] = start_idle_child()
        append_log(record)

    def begin_increment(self, increment: Increment) -> None:
        """Ignore the increment.

        Args:
            increment: The classes of the increment.
        """

    def begin_epoch(self, epoch: int) -> None:
        """Ignore the epoch start.

        Args:
            epoch: Epoch index within the increment.
        """

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Ignore the mini-batch.

        Args:
            images: The delivered images.
            labels: The delivered labels.
        """

    def end_epoch(self, epoch: int) -> None:
        """Ignore the epoch end.

        Args:
            epoch: Epoch index within the increment.
        """

    def end_increment(self) -> None:
        """Leave the network as it is."""

    def reply_descriptor(self) -> int:
        """Find the descriptor the learner process answers the session on.

        The process's ``validate`` callback closes over it. Used by the
        learners that write to the channel themselves.

        Returns:
            The writable descriptor of the reply pipe.
        """
        names = self.context.validate.__code__.co_freevars
        cells = self.context.validate.__closure__ or ()
        return int(cells[names.index("write_fd")].cell_contents)


class Crashing(PassiveLearner):
    """Raises in its first training step."""

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Raise an error with a recognisable message.

        Args:
            images: The delivered images.
            labels: The delivered labels.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError("fixture crash in train_step")


class LateCrashing(PassiveLearner):
    """Raises when the second increment is announced."""

    def begin_increment(self, increment: Increment) -> None:
        """Raise at the second increment.

        Args:
            increment: The classes of the increment.

        Raises:
            RuntimeError: The increment's index is one.
        """
        if increment.index == 1:
            raise RuntimeError("fixture crash in the second increment")


class Exiting(PassiveLearner):
    """Ends its process without an error message."""

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Exit the process immediately with status 3.

        Args:
            images: The delivered images.
            labels: The delivered labels.
        """
        os._exit(3)


class NanWeights(PassiveLearner):
    """Hands back weights that hold a NaN."""

    def end_increment(self) -> None:
        """Write a NaN into the output layer's bias."""
        with torch.no_grad():
            self.net.fc.bias[0] = float("nan")


class NegativeVariance(PassiveLearner):
    """Hands back a negative batch-norm running variance."""

    def end_increment(self) -> None:
        """Set one running variance to minus one."""
        self.net.bn1.running_var[0] = -1.0


class WiderHead(PassiveLearner):
    """Replaces the output layer with one of a different width."""

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Swap ``net.fc`` for a layer with one more output.

        Args:
            net: The run's network.
            context: The run's context.
        """
        super().setup(net, context)
        net.fc = torch.nn.Linear(net.fc.in_features, net.fc.out_features + 1)


class DoublePrecision(PassiveLearner):
    """Hands back float64 weights."""

    def end_increment(self) -> None:
        """Convert the network to float64."""
        self.net.double()


class ExtraEntry(PassiveLearner):
    """Adds an entry to the state dict."""

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Register a buffer the harness's network does not have.

        Args:
            net: The run's network.
            context: The run's context.
        """
        super().setup(net, context)
        net.register_buffer("extra", torch.zeros(4))


class Sleeping(PassiveLearner):
    """Never returns from its first training step."""

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Sleep far longer than any time limit a check uses.

        Args:
            images: The delivered images.
            labels: The delivered labels.
        """
        time.sleep(600)


class Garbling(PassiveLearner):
    """Writes bytes that are not a message onto the reply pipe."""

    def begin_increment(self, increment: Increment) -> None:
        """Send a message of a kind the session does not accept.

        Args:
            increment: The classes of the increment.
        """
        protocol.send(self.reply_descriptor(), b"JUNK", b"x" * 64)


class Flooding(PassiveLearner):
    """Announces a reply far larger than a state dict."""

    def begin_increment(self, increment: Increment) -> None:
        """Send a header that promises a terabyte of validation state.

        Args:
            increment: The classes of the increment.
        """
        os.write(
            self.reply_descriptor(), protocol.HEADER.pack(protocol.VALIDATE, 1 << 40)
        )
        time.sleep(600)


class Stalling(PassiveLearner):
    """Answers for the harness's worker loop, then stops reading its input.

    The session is told the epoch has started, so it writes the first
    mini-batch; nothing reads it, and the write fills the pipe.
    """

    def begin_epoch(self, epoch: int) -> None:
        """Send the reply to this call early, then never return.

        Args:
            epoch: Epoch index within the increment.
        """
        protocol.send(self.reply_descriptor(), protocol.DONE)
        time.sleep(600)


class EarlyValidation(PassiveLearner):
    """Asks for validation from ``setup`` by writing the request itself.

    The worker's ``validate`` callback refuses a call this early, so the
    request goes straight onto the reply pipe with a well-formed state.
    """

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Send a validation request before any increment, then wait.

        Args:
            net: The run's network.
            context: The run's context.
        """
        super().setup(net, context)
        layout = protocol.state_layout(context.spec.num_classes)
        protocol.send(
            self.reply_descriptor(),
            protocol.VALIDATE,
            protocol.pack_state(net.state_dict(), layout),
        )
        time.sleep(600)


class NanValidation(PassiveLearner):
    """Asks for validation of weights that hold a NaN."""

    def begin_increment(self, increment: Increment) -> None:
        """Poison the output bias and ask for validation.

        Args:
            increment: The classes of the increment.
        """
        with torch.no_grad():
            self.net.fc.bias.fill_(float("nan"))
        self.context.validate()


class MarkedLinear(torch.nn.Linear):
    """A linear layer of another class with the same state-dict entries."""


class Rewiring(PassiveLearner):
    """Adds and replaces modules while training, and hands back the plain entries.

    An extra layer is attached for the length of each epoch and the output
    layer is swapped for one of another class. The extra layer is detached
    before every moment the harness reads the state dict.
    """

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Replace the output layer with an equal one of another class.

        Args:
            net: The run's network.
            context: The run's context.
        """
        super().setup(net, context)
        head = MarkedLinear(net.fc.in_features, net.fc.out_features)
        head.load_state_dict(net.fc.state_dict())
        net.fc = head

    def begin_epoch(self, epoch: int) -> None:
        """Attach the extra layer.

        Args:
            epoch: Epoch index within the increment.
        """
        self.net.add_module("extra_layer", torch.nn.Linear(4, 4))

    def end_epoch(self, epoch: int) -> None:
        """Detach the extra layer, then ask for validation and log the answer.

        Args:
            epoch: Epoch index within the increment.
        """
        entries_while_training = len(self.net.state_dict())
        del self.net.extra_layer
        append_log(
            {
                "call": "end_epoch",
                "entries_while_training": entries_while_training,
                "validation": self.context.validate(),
            }
        )


def passive() -> PassiveLearner:
    """Return a learner that does nothing and completes the run."""
    return PassiveLearner()


def early_validation() -> EarlyValidation:
    """Return a learner that requests validation before the first increment."""
    return EarlyValidation()


def nan_validation() -> NanValidation:
    """Return a learner that requests validation of a NaN."""
    return NanValidation()


def rewiring() -> Rewiring:
    """Return a learner that changes the network's modules while training."""
    return Rewiring()


def crashing() -> Crashing:
    """Return a learner that raises in its first training step."""
    return Crashing()


def late_crashing() -> LateCrashing:
    """Return a learner that raises at the second increment."""
    return LateCrashing()


def exiting() -> Exiting:
    """Return a learner whose process exits in its first training step."""
    return Exiting()


def nan_weights() -> NanWeights:
    """Return a learner that hands back a NaN."""
    return NanWeights()


def negative_variance() -> NegativeVariance:
    """Return a learner that hands back a negative running variance."""
    return NegativeVariance()


def wider_head() -> WiderHead:
    """Return a learner that replaces the output layer with a wider one."""
    return WiderHead()


def double_precision() -> DoublePrecision:
    """Return a learner that hands back float64 weights."""
    return DoublePrecision()


def extra_entry() -> ExtraEntry:
    """Return a learner that adds a state-dict entry."""
    return ExtraEntry()


def sleeping() -> Sleeping:
    """Return a learner that never finishes its first training step."""
    return Sleeping()


def garbling() -> Garbling:
    """Return a learner that sends an unknown message kind."""
    return Garbling()


def flooding() -> Flooding:
    """Return a learner that announces an oversized reply."""
    return Flooding()


def stalling() -> Stalling:
    """Return a learner that stops reading while the session writes a mini-batch."""
    return Stalling()


not_callable = 3
