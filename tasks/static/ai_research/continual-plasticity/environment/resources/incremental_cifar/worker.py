"""The learner process: holds the network and runs the learner's methods.

Started by :mod:`incremental_cifar.session`, which sends the initial weights,
the classes of each increment and one mini-batch at a time over this
process's standard input, and reads replies from its standard output.
Anything the learner prints goes to standard error.
"""

import dataclasses
import importlib
import os
import sys
import traceback
from collections.abc import Callable

import torch

from incremental_cifar import protocol
from incremental_cifar.learner import Increment, Learner, RunContext
from incremental_cifar.resnet import ResNet18
from incremental_cifar.spec import ProblemSpec


def load_factory(reference: str) -> Callable[[], Learner]:
    """Resolve a ``module:attribute`` reference to a learner factory.

    Args:
        reference: An importable module name, a colon, and the name of a
            callable in it that takes no arguments and returns a learner.

    Returns:
        The callable.

    Raises:
        ValueError: The reference has no colon.
        TypeError: The reference does not name a callable.
    """
    module_name, _, attribute = reference.partition(":")
    if not attribute:
        raise ValueError(f"expected module:factory, got {reference!r}")
    factory = getattr(importlib.import_module(module_name), attribute, None)
    if not callable(factory):
        raise TypeError(f"{reference!r} is not callable")
    return factory


def serve(read_fd: int, write_fd: int) -> None:
    """Run one learner until the session closes the channel.

    The process's CPU thread count is fixed first; see
    :func:`incremental_cifar.protocol.limit_threads`.

    Args:
        read_fd: Descriptor carrying the session's messages.
        write_fd: Descriptor for replies.

    Raises:
        protocol.ProtocolError: The session closed the channel or sent an
            unexpected message.
    """
    protocol.limit_threads()
    _, payload = protocol.receive(read_fd, {protocol.SETUP: protocol.JSON_LIMIT})
    setup = protocol.decode(payload)
    spec = ProblemSpec(
        **{
            field.name: _coerce(setup["spec"][field.name])
            for field in dataclasses.fields(ProblemSpec)
        }
    )
    layout = protocol.state_layout(spec.num_classes)
    state_size = protocol.layout_size(layout)
    device = torch.device(setup["device"])
    for path in reversed(setup["paths"]):
        sys.path.insert(0, path)

    _, payload = protocol.receive(read_fd, {protocol.STATE: state_size})
    net = ResNet18(spec.num_classes)
    net.load_state_dict(protocol.unpack_state(payload, layout))
    net.to(device).train()
    torch.manual_seed(setup["seed"])

    started = False

    def validate() -> float:
        if not started:
            raise RuntimeError(
                "validate() is available from the first begin_increment call"
            )
        protocol.send(
            write_fd, protocol.VALIDATE, protocol.pack_state(net.state_dict(), layout)
        )
        _, reply = protocol.receive(read_fd, {protocol.VALIDATED: protocol.JSON_LIMIT})
        return float(protocol.decode(reply)["accuracy"])

    learner = load_factory(setup["learner"])()
    learner.setup(
        net, RunContext(spec=spec, seed=setup["seed"], device=device, validate=validate)
    )
    protocol.send(write_fd, protocol.DONE)

    batch_limit = 8 + spec.batch_size * (3 * 32 * 32 * 4 + 8)
    limits = {
        protocol.BEGIN_INCREMENT: protocol.JSON_LIMIT,
        protocol.BEGIN_EPOCH: protocol.JSON_LIMIT,
        protocol.STEP: batch_limit,
        protocol.END_EPOCH: protocol.JSON_LIMIT,
        protocol.END_INCREMENT: 0,
    }
    while True:
        try:
            kind, payload = protocol.receive(read_fd, limits)
        except protocol.ProtocolError:
            return
        if kind == protocol.STEP:
            images, labels = protocol.unpack_batch(payload)
            learner.train_step(images.to(device), labels.to(device))
        elif kind == protocol.BEGIN_INCREMENT:
            record = protocol.decode(payload)
            class_ids = torch.tensor(
                record["class_ids"], dtype=torch.int64, device=device
            )
            started = True
            learner.begin_increment(
                Increment(record["index"], class_ids, class_ids[-record["new"] :])
            )
        elif kind == protocol.BEGIN_EPOCH:
            learner.begin_epoch(protocol.decode(payload)["epoch"])
        elif kind == protocol.END_EPOCH:
            learner.end_epoch(protocol.decode(payload)["epoch"])
        else:
            learner.end_increment()
            protocol.send(
                write_fd, protocol.STATE, protocol.pack_state(net.state_dict(), layout)
            )
            continue
        protocol.send(write_fd, protocol.DONE)


def _coerce(value: object) -> object:
    """Turn JSON lists back into the tuples the problem constants use.

    Args:
        value: A decoded JSON value.

    Returns:
        A tuple for a list, otherwise the value unchanged.
    """
    return tuple(value) if isinstance(value, list) else value


def main() -> int:
    """Serve on standard input and output, reporting a failure before exiting.

    Returns:
        Zero when the session closed the channel normally, one after an error
        in the learner.
    """
    read_fd = os.dup(0)
    write_fd = os.dup(1)
    os.dup2(2, 1)
    try:
        serve(read_fd, write_fd)
    except Exception:  # noqa: BLE001 - any learner error is reported to the session before exiting
        text = traceback.format_exc()
        sys.stderr.write(text)
        try:
            protocol.send(
                write_fd, protocol.FAILED, text.encode("utf-8")[-protocol.TEXT_LIMIT :]
            )
        except protocol.ProtocolError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
