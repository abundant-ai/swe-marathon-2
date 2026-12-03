"""Task streams built from an image classification dataset."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np
import torch

from plasticity_retention_runtime.networks import build_network, network_bytes
from plasticity_retention_runtime.spec import (
    NetworkFamily,
    StreamSpec,
    state_limit_bytes,
)

StreamKind = Literal["input_permutation", "class_incremental", "label_reassignment"]


@dataclass(frozen=True)
class Dataset:
    """An image classification dataset held in memory.

    Attributes:
        name: Short name used in stream definitions.
        train_x: Training images, uint8, shape (N, C, H, W).
        train_y: Training labels, int64, shape (N,), values in [0, n_classes).
        test_x: Held-out images in the same layout.
        test_y: Held-out labels.
        n_classes: Number of distinct labels.
    """

    name: str
    train_x: np.ndarray
    train_y: np.ndarray
    test_x: np.ndarray
    test_y: np.ndarray
    n_classes: int


@dataclass(frozen=True)
class StreamConfig:
    """Definition of one stream.

    Attributes:
        name: Identifier of the stream.
        dataset: Name of the dataset the stream draws from.
        kind: How tasks differ. "input_permutation" permutes pixels differently
            in each task and keeps labels. "class_incremental" introduces new
            classes in each task. "label_reassignment" draws classes for each
            task and assigns them to output units afresh, so tasks contradict.
        n_tasks: Number of tasks.
        examples_per_task: Mean number of training examples in a task.
        length_jitter: Each task's length is drawn uniformly within this
            fraction of the mean, so task changes are not evenly spaced.
        batch_size: Examples per mini-batch. Batches are cut from the whole
            stream, so one batch can hold examples of two tasks.
        family: Network family.
        hidden_sizes: Fully connected layer widths.
        conv_channels: Convolution channels; empty for "mlp".
        classes_per_task: New classes per task for "class_incremental";
            classes drawn per task for "label_reassignment"; ignored otherwise.
        n_outputs: Output units. Zero means one per class the stream uses.
        test_examples_per_task: Largest held-out sample kept for each task.
        seed: Seed for every random choice in the stream.
        time_limit_seconds: Time allowed for all observe() calls.
    """

    name: str
    dataset: str
    kind: StreamKind
    n_tasks: int
    examples_per_task: int
    batch_size: int
    family: NetworkFamily
    hidden_sizes: tuple[int, ...]
    conv_channels: tuple[int, ...] = ()
    length_jitter: float = 0.3
    classes_per_task: int = 2
    n_outputs: int = 0
    test_examples_per_task: int = 500
    seed: int = 0
    time_limit_seconds: float = 600.0


@dataclass(frozen=True)
class Task:
    """One task of a stream.

    Attributes:
        index: Position of the task in the stream.
        label_map: Output unit for each dataset class, or -1 for classes the
            task does not use. Shape (n_classes,).
        pixel_permutation: Order in which the H*W pixel positions are read, or
            None when inputs are not permuted.
        first_example: Offset of the task's first example in the stream.
        end_example: Offset one past the task's last example.
    """

    index: int
    label_map: np.ndarray
    pixel_permutation: np.ndarray | None
    first_example: int
    end_example: int


def load_dataset(path: Path) -> Dataset:
    """Read a dataset stored as a NumPy archive.

    Args:
        path: An .npz file with train_x, train_y, test_x, and test_y arrays.
            The file stem is used as the dataset name.

    Returns:
        The dataset with labels as int64 and the class count inferred from
        the training labels.
    """
    with np.load(path) as archive:
        train_y = archive["train_y"].astype(np.int64)
        return Dataset(
            name=path.stem,
            train_x=archive["train_x"],
            train_y=train_y,
            test_x=archive["test_x"],
            test_y=archive["test_y"].astype(np.int64),
            n_classes=int(train_y.max()) + 1,
        )


def task_lengths(config: StreamConfig) -> np.ndarray:
    """Draw the number of training examples in each task.

    Args:
        config: The stream definition.

    Returns:
        One length per task, each at least one batch long, drawn uniformly
        within length_jitter of examples_per_task.
    """
    rng = np.random.default_rng([config.seed, 1])
    low = config.examples_per_task * (1 - config.length_jitter)
    high = config.examples_per_task * (1 + config.length_jitter)
    lengths = rng.uniform(low, high, size=config.n_tasks).round().astype(np.int64)
    return np.maximum(lengths, config.batch_size)


def task_label_maps(config: StreamConfig, n_classes: int) -> tuple[np.ndarray, int]:
    """Decide which classes each task uses and which output unit each maps to.

    Args:
        config: The stream definition.
        n_classes: Number of classes in the dataset.

    Returns:
        An int64 array of shape (n_tasks, n_classes) holding the output unit
        of each class in each task, or -1 where the task does not use the
        class, and the number of output units of the stream.

    Raises:
        ValueError: The dataset has too few classes for the requested tasks,
            or n_outputs is smaller than the stream needs.
    """
    rng = np.random.default_rng([config.seed, 2])
    maps = np.full((config.n_tasks, n_classes), -1, dtype=np.int64)
    if config.kind == "input_permutation":
        needed = n_classes
        maps[:] = np.arange(n_classes)
    elif config.kind == "class_incremental":
        needed = config.n_tasks * config.classes_per_task
        if needed > n_classes:
            raise ValueError("Not enough classes for a class-incremental stream")
        order = rng.permutation(n_classes)[:needed]
        for task, group in enumerate(
            order.reshape(config.n_tasks, config.classes_per_task)
        ):
            maps[task, group] = task * config.classes_per_task + np.arange(len(group))
    else:
        needed = config.classes_per_task
        if needed > n_classes:
            raise ValueError("Not enough classes for a label-reassignment stream")
        n_outputs = config.n_outputs or needed
        for task in range(config.n_tasks):
            classes = rng.permutation(n_classes)[:needed]
            maps[task, classes] = rng.permutation(n_outputs)[:needed]
    n_outputs = config.n_outputs or needed
    if n_outputs < needed:
        raise ValueError("n_outputs is smaller than the stream needs")
    return maps, n_outputs


def repeated_draw(pool: np.ndarray, count: int, rng: np.random.Generator) -> np.ndarray:
    """Draw count items from pool, reshuffling the pool each time it runs out."""
    passes = math.ceil(count / len(pool))
    return np.concatenate([rng.permutation(pool) for _ in range(passes)])[:count]


class Stream:
    """A sequence of tasks delivered as mini-batches, with a held-out set per task."""

    def __init__(self, config: StreamConfig, dataset: Dataset) -> None:
        """Lay out the tasks of a stream.

        Args:
            config: The stream definition.
            dataset: The dataset named by config.dataset.
        """
        self.config = config
        self.dataset = dataset
        self.compatible = config.kind != "label_reassignment"
        lengths = task_lengths(config)
        ends = np.cumsum(lengths)
        maps, self.n_outputs = task_label_maps(config, dataset.n_classes)
        pixels = dataset.train_x.shape[2] * dataset.train_x.shape[3]
        rng = np.random.default_rng([config.seed, 3])
        self.tasks: tuple[Task, ...] = tuple(
            Task(
                index=index,
                label_map=maps[index],
                pixel_permutation=(
                    rng.permutation(pixels)
                    if config.kind == "input_permutation"
                    else None
                ),
                first_example=int(ends[index] - lengths[index]),
                end_example=int(ends[index]),
            )
            for index in range(config.n_tasks)
        )
        self.n_examples = int(ends[-1])
        self.n_batches = math.ceil(self.n_examples / config.batch_size)
        self._train_indices = lru_cache(maxsize=4)(self._draw_train_indices)

    def _draw_train_indices(self, task_index: int) -> np.ndarray:
        """Choose the training examples of one task, in the order delivered."""
        task = self.tasks[task_index]
        rng = np.random.default_rng([self.config.seed, 4, task_index])
        pool = np.flatnonzero(task.label_map[self.dataset.train_y] >= 0)
        return repeated_draw(pool, task.end_example - task.first_example, rng)

    def _prepare(
        self, images: np.ndarray, labels: np.ndarray, task: Task
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Apply a task's input permutation and label map to raw examples."""
        inputs = torch.from_numpy(images).float().div_(255.0)
        if task.pixel_permutation is not None:
            shape = inputs.shape
            inputs = inputs.flatten(start_dim=2)[:, :, task.pixel_permutation].reshape(
                shape
            )
        return inputs, torch.from_numpy(task.label_map[labels])

    def task_of_example(self, offset: int) -> int:
        """Return the index of the task that delivers the example at offset."""
        ends = [task.end_example for task in self.tasks]
        return int(np.searchsorted(ends, offset, side="right"))

    def batch(self, index: int) -> tuple[torch.Tensor, torch.Tensor]:
        """Build one mini-batch of the stream.

        Args:
            index: Zero-based batch number, below n_batches.

        Returns:
            Inputs as float32 in [0, 1] with shape (batch, C, H, W) and labels
            as int64 output-unit indices, both on the CPU. The last batch of
            the stream can be shorter than batch_size.
        """
        start = index * self.config.batch_size
        stop = min(start + self.config.batch_size, self.n_examples)
        parts: list[tuple[torch.Tensor, torch.Tensor]] = []
        offset = start
        while offset < stop:
            task = self.tasks[self.task_of_example(offset)]
            upto = min(stop, task.end_example)
            chosen = self._train_indices(task.index)[
                offset - task.first_example : upto - task.first_example
            ]
            parts.append(
                self._prepare(
                    self.dataset.train_x[chosen], self.dataset.train_y[chosen], task
                )
            )
            offset = upto
        return torch.cat([p[0] for p in parts]), torch.cat([p[1] for p in parts])

    def batches(self, first: int = 0) -> Iterator[tuple[torch.Tensor, torch.Tensor]]:
        """Yield the mini-batches of the stream in order, starting at batch first."""
        for index in range(first, self.n_batches):
            yield self.batch(index)

    def batches_until_task_ends(self, task_index: int) -> int:
        """Return how many batches deliver every example of a task."""
        return math.ceil(self.tasks[task_index].end_example / self.config.batch_size)

    def sample(
        self, task_index: int, count: int, rng: np.random.Generator
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Draw random training examples of one task, outside the stream order.

        Useful for training a comparison network on one task or on a mix of
        tasks. Does not change what batch() delivers.

        Args:
            task_index: Index of the task.
            count: Number of examples to draw, with replacement.
            rng: Source of randomness.

        Returns:
            Inputs and labels in the same layout as batch().
        """
        task = self.tasks[task_index]
        pool = np.flatnonzero(task.label_map[self.dataset.train_y] >= 0)
        chosen = np.sort(rng.choice(pool, size=count))
        return self._prepare(
            self.dataset.train_x[chosen], self.dataset.train_y[chosen], task
        )

    def test_set(self, task_index: int) -> tuple[torch.Tensor, torch.Tensor]:
        """Build the held-out examples of one task.

        Args:
            task_index: Index of the task.

        Returns:
            Inputs and labels in the same layout as batch(), holding at most
            test_examples_per_task held-out examples of the task's classes.
        """
        task = self.tasks[task_index]
        rng = np.random.default_rng([self.config.seed, 5, task_index])
        pool = np.flatnonzero(task.label_map[self.dataset.test_y] >= 0)
        chosen = np.sort(rng.permutation(pool)[: self.config.test_examples_per_task])
        return self._prepare(
            self.dataset.test_x[chosen], self.dataset.test_y[chosen], task
        )


def build_stream(config: StreamConfig, dataset: Dataset) -> Stream:
    """Create the stream a definition describes.

    Args:
        config: The stream definition.
        dataset: The dataset named by config.dataset.

    Returns:
        The stream. The same definition and dataset always give the same stream.
    """
    return Stream(config, dataset)


def spec_for(stream: Stream, device: str) -> StreamSpec:
    """Build the specification a learner receives for a stream.

    Args:
        stream: The stream the learner will observe.
        device: Torch device string for the network and the batches.

    Returns:
        The specification, with the state allowance computed from the size of
        the stream's network and inputs.
    """
    config = stream.config
    input_shape = tuple(int(size) for size in stream.dataset.train_x.shape[1:])
    draft = StreamSpec(
        input_shape=input_shape,
        n_outputs=stream.n_outputs,
        family=config.family,
        hidden_sizes=tuple(config.hidden_sizes),
        conv_channels=tuple(config.conv_channels),
        device="cpu",
        state_limit_bytes=0,
        time_limit_seconds=config.time_limit_seconds,
    )
    size = network_bytes(build_network(draft))
    return StreamSpec(
        input_shape=input_shape,
        n_outputs=stream.n_outputs,
        family=config.family,
        hidden_sizes=tuple(config.hidden_sizes),
        conv_channels=tuple(config.conv_channels),
        device=device,
        state_limit_bytes=state_limit_bytes(size, input_shape),
        time_limit_seconds=config.time_limit_seconds,
    )
