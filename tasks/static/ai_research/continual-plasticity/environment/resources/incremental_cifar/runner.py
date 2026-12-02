"""The training loop: increments, epochs, mini-batches and accuracy."""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import torch
from torch import Tensor

from incremental_cifar import data
from incremental_cifar.learner import Increment, Learner, RunContext
from incremental_cifar.resnet import build_resnet18
from incremental_cifar.spec import ProblemSpec


@dataclass(frozen=True)
class IncrementRecord:
    """What was measured at the end of one increment.

    Attributes:
        index: Zero-based increment index.
        num_classes: Classes seen during the increment.
        test_accuracy: Accuracy in [0, 1] on the test images of the seen
            classes, or ``None`` when the run had no test images.
        validation_accuracy: Accuracy in [0, 1] on the held-out validation
            images of the seen classes.
        seconds: Wall-clock training time of the increment, without the
            final accuracy measurements.
    """

    index: int
    num_classes: int
    test_accuracy: float | None
    validation_accuracy: float
    seconds: float


@dataclass(frozen=True)
class RunResult:
    """The outcome of one run.

    Attributes:
        seed: Seed of the run.
        class_order: Dataset class ids in arrival order.
        increments: One record per completed increment, in order.
    """

    seed: int
    class_order: tuple[int, ...]
    increments: tuple[IncrementRecord, ...]


def accuracy(
    net: torch.nn.Module,
    images: data.LabelledImages,
    class_ids: Tensor,
    batch_size: int,
) -> float:
    """Measure classification accuracy among the seen classes.

    The network runs in evaluation mode without gradients and is returned to
    the mode it was in. Only the outputs listed in ``class_ids`` compete.

    Args:
        net: The network to measure.
        images: Unaugmented images and their positions in the seen order.
        class_ids: Output index of each seen class, in arrival order.
        batch_size: Images per forward pass.

    Returns:
        The fraction of images whose largest seen-class logit is the labelled
        class; ``nan`` when ``images`` is empty.
    """
    was_training = net.training
    net.eval()
    correct = 0
    with torch.no_grad():
        for start in range(0, images.labels.shape[0], batch_size):
            logits = net(images.images[start : start + batch_size])[:, class_ids]
            correct += int(
                (logits.argmax(1) == images.labels[start : start + batch_size]).sum()
            )
    net.train(was_training)
    total = int(images.labels.shape[0])
    return correct / total if total else float("nan")


def run(
    make_learner: Callable[[], Learner],
    arrays: data.ImageArrays,
    spec: ProblemSpec,
    seed: int,
    device: torch.device,
    max_increments: int | None = None,
    on_increment: Callable[[IncrementRecord, torch.nn.Module], None] | None = None,
) -> RunResult:
    """Train one network through the class-incremental sequence.

    The seed fixes the class order, the network's initial weights and the
    data stream (shuffling and augmentation). The data stream uses its own
    generator, so two learners run with the same seed see identical
    mini-batches whatever random numbers they draw themselves.

    Args:
        make_learner: Creates the learner for this run; called once.
        arrays: The image set. Empty test arrays skip test accuracy.
        spec: Constants of the problem.
        seed: Seed of the run.
        device: Device for the network and the data.
        max_increments: Stop after this many increments; ``None`` runs all.
        on_increment: Called after each increment with its record and the
            network, for example to save progress.

    Returns:
        The class order and one record per completed increment.
    """
    torch.manual_seed(seed)
    np.random.seed(seed % 2**32)
    order = data.class_order(seed, spec.num_classes)
    train_index, validation_index = data.split_train_validation(
        arrays.train_labels, spec
    )
    stream = torch.Generator(device=device)
    stream.manual_seed(seed)

    net = build_resnet18(spec.num_classes).to(device)
    net.train()
    current: dict[str, object] = {}

    def validate() -> float:
        return accuracy(
            net, current["validation"], current["class_ids"], spec.eval_batch_size
        )  # type: ignore[arg-type]

    learner = make_learner()
    learner.setup(
        net, RunContext(spec=spec, seed=seed, device=device, validate=validate)
    )

    records: list[IncrementRecord] = []
    total = (
        spec.num_increments
        if max_increments is None
        else min(max_increments, spec.num_increments)
    )
    for index in range(total):
        seen = order[: spec.classes_seen(index)]
        class_ids = torch.from_numpy(seen).to(device)
        train = data.to_device(
            arrays.train_images[train_index],
            arrays.train_labels[train_index],
            seen,
            spec,
            device,
        )
        current["validation"] = data.to_device(
            arrays.train_images[validation_index],
            arrays.train_labels[validation_index],
            seen,
            spec,
            device,
        )
        current["class_ids"] = class_ids
        test = data.to_device(
            arrays.test_images, arrays.test_labels, seen, spec, device
        )
        new_count = spec.classes_seen(index) - (
            spec.classes_seen(index - 1) if index else 0
        )

        started = time.perf_counter()
        learner.begin_increment(Increment(index, class_ids, class_ids[-new_count:]))
        count = int(train.labels.shape[0])
        for epoch in range(spec.epochs_per_increment):
            learner.begin_epoch(epoch)
            shuffled = torch.randperm(count, device=device, generator=stream)
            for start in range(0, count, spec.batch_size):
                batch = shuffled[start : start + spec.batch_size]
                images = data.augment(train.images[batch], spec, stream)
                learner.train_step(images, train.labels[batch])
            learner.end_epoch(epoch)
        learner.end_increment()
        seconds = time.perf_counter() - started

        has_test = int(test.labels.shape[0]) > 0
        record = IncrementRecord(
            index=index,
            num_classes=int(seen.size),
            test_accuracy=accuracy(net, test, class_ids, spec.eval_batch_size)
            if has_test
            else None,
            validation_accuracy=validate(),
            seconds=seconds,
        )
        records.append(record)
        if on_increment is not None:
            on_increment(record, net)
    return RunResult(
        seed=seed, class_order=tuple(int(c) for c in order), increments=tuple(records)
    )


def shortened(spec: ProblemSpec, epochs_per_increment: int) -> ProblemSpec:
    """Return a copy of the problem with fewer epochs per increment.

    Args:
        spec: The problem to shorten.
        epochs_per_increment: Epochs each increment trains for.

    Returns:
        A new spec; results from it are not comparable with full runs.
    """
    return replace(spec, epochs_per_increment=epochs_per_increment)
