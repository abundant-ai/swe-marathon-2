"""Running a learner on a stream and measuring what its saved state can do."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
import torch

from plasticity_retention_runtime.checkpoint import CheckpointError
from plasticity_retention_runtime.spec import StreamSpec
from plasticity_retention_runtime.streams import Stream, spec_for


class LearnerLike(Protocol):
    """The methods run_stream calls on a learner."""

    def observe(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Learn from one mini-batch."""

    def predict(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one row of class scores per input."""

    def save(self, path: Path) -> None:
        """Write all learner state to one file."""


# Given a saved file, returns a function that maps a batch of inputs on the
# CPU to the class scores a learner restored from that file predicts.
OpenSaved = Callable[[Path], Callable[[torch.Tensor], torch.Tensor]]
PREDICT_BATCH = 256


@dataclass(frozen=True)
class ReadPlan:
    """When the learner is saved and what is measured at each save.

    Attributes:
        save_every: The learner is saved before the first batch, after every
            save_every batches, and after the last batch. The interval does
            not depend on where tasks change.
        current: Tasks whose accuracy on incoming examples is reported.
        online_batches: Largest number of upcoming batches a learner restored
            from a save is asked to predict.
        earlier: For a number of batches observed, the completed tasks whose
            held-out accuracy is measured as retained knowledge.
    """

    save_every: int
    current: tuple[int, ...]
    earlier: dict[int, tuple[int, ...]]
    online_batches: int = 8


@dataclass
class StreamMeasurement:
    """What was measured while a learner observed a stream.

    Attributes:
        current_task_accuracy: For each measured task, the accuracy on its
            training examples as they arrive: a learner restored from each
            save predicts a sample of the batches delivered before the next
            save.
        online_counts: Correct and total predictions behind each entry.
        earlier_task_accuracy: For each retention read, the batch count and
            the mean held-out accuracy over the earlier tasks measured there.
            Empty for streams whose tasks contradict each other.
        observe_seconds: Total wall-clock time spent in observe() and in
            predict().
        largest_checkpoint_bytes: Size of the largest file save() wrote.
        time_limit_seconds: The stream's allowance for that time.
        state_limit_bytes: The stream's state allowance.
    """

    current_task_accuracy: dict[int, float] = field(default_factory=dict)
    online_counts: dict[int, list[int]] = field(default_factory=dict)
    earlier_task_accuracy: list[tuple[int, float]] = field(default_factory=list)
    observe_seconds: float = 0.0
    largest_checkpoint_bytes: int = 0
    time_limit_seconds: float = 0.0
    state_limit_bytes: int = 0


def last_save_at_or_before(batches: int, save_every: int) -> int:
    """Return the latest save point that is not after a batch count."""
    return max(save_every, (batches // save_every) * save_every)


def plan_reads(
    stream: Stream,
    current_tasks: Sequence[int],
    saves_per_task: int = 20,
    retention_reads: int = 5,
    earlier_tasks_per_read: int = 20,
) -> ReadPlan:
    """Decide the save interval and what is measured at each save.

    Called by run_stream before the first batch. Saves fall on a regular grid
    of batch counts, so no learner call is tied to a task change.

    Args:
        stream: The stream to be observed.
        current_tasks: Tasks whose accuracy on incoming examples is reported.
        saves_per_task: Approximate number of saves during an average task.
        retention_reads: Number of evenly spaced reads of earlier tasks.
        earlier_tasks_per_read: Largest number of earlier tasks measured at
            one read; more are sampled down with the stream's seed.

    Returns:
        The plan. Retention reads are empty for a stream whose tasks
        contradict each other.
    """
    config = stream.config
    mean_batches = stream.n_batches / config.n_tasks
    save_every = max(1, round(mean_batches / saves_per_task))
    earlier: dict[int, tuple[int, ...]] = {}
    if stream.compatible:
        rng = np.random.default_rng([config.seed, 6])
        for read in range(1, retention_reads + 1):
            target = round(stream.n_batches * read / retention_reads)
            point = min(last_save_at_or_before(target, save_every), stream.n_batches)
            if read == retention_reads:
                point = stream.n_batches
            ended = [
                task.index
                for task in stream.tasks
                if stream.batches_until_task_ends(task.index) <= point
            ]
            # The most recently completed task counts as current, not earlier.
            done = ended[:-1]
            if len(done) > earlier_tasks_per_read:
                done = sorted(
                    rng.choice(done, earlier_tasks_per_read, replace=False).tolist()
                )
            if done:
                earlier[point] = tuple(done)
    return ReadPlan(save_every, tuple(current_tasks), earlier)


def save_points(plan: ReadPlan, n_batches: int) -> list[int]:
    """List the batch counts after which the learner is saved, starting at 0."""
    points = list(range(0, n_batches + 1, plan.save_every))
    if not points or points[-1] != n_batches:
        points.append(n_batches)
    return points


class SavedReader:
    """Measures what a learner restored from a saved file predicts."""

    def __init__(self, stream: Stream, spec: StreamSpec, open_saved: OpenSaved) -> None:
        """Remember the stream and how a saved file is turned into predictions.

        Args:
            stream: The stream whose examples are predicted.
            spec: The stream's specification.
            open_saved: Restores a learner from a file and returns its
                prediction function.
        """
        self.stream = stream
        self.spec = spec
        self.open_saved = open_saved

    def correct(
        self,
        predict: Callable[[torch.Tensor], torch.Tensor],
        inputs: torch.Tensor,
        labels: torch.Tensor,
    ) -> np.ndarray:
        """Return which inputs a restored learner classifies correctly.

        Args:
            predict: Prediction function of a restored learner.
            inputs: Inputs on the CPU.
            labels: Their classes.

        Returns:
            One boolean per input. Scores that are not finite count as wrong.

        Raises:
            CheckpointError: predict returned something other than one row
                of n_outputs scores per input.
        """
        right = []
        for start in range(0, len(labels), PREDICT_BATCH):
            part = inputs[start : start + PREDICT_BATCH]
            scores = predict(part)
            if not isinstance(scores, torch.Tensor) or tuple(scores.shape) != (
                len(part),
                self.spec.n_outputs,
            ):
                raise CheckpointError(
                    f"predict must return scores of shape (batch, {self.spec.n_outputs})"
                )
            scores = scores.detach().float().cpu()
            finite = torch.isfinite(scores).all(dim=1)
            right.append(
                (scores.argmax(dim=1) == labels[start : start + PREDICT_BATCH]) & finite
            )
        return torch.cat(right).numpy()

    def earlier_accuracy(
        self,
        predict: Callable[[torch.Tensor], torch.Tensor],
        tasks: Sequence[int],
        batches: int,
    ) -> float:
        """Return the mean held-out accuracy over earlier tasks.

        The held-out examples of all the tasks are mixed and shuffled before
        they are predicted, so a batch says nothing about which task its
        examples belong to.

        Args:
            predict: Prediction function of a restored learner.
            tasks: The earlier tasks measured at this read.
            batches: Number of batches observed; seeds the shuffle.

        Returns:
            The mean over tasks of the fraction classified correctly.
        """
        sets = [self.stream.test_set(task) for task in tasks]
        inputs = torch.cat([part[0] for part in sets])
        labels = torch.cat([part[1] for part in sets])
        owner = np.concatenate(
            [
                np.full(len(part[1]), task)
                for task, part in zip(tasks, sets, strict=True)
            ]
        )
        order = np.random.default_rng(
            [self.stream.config.seed, 8, batches]
        ).permutation(len(labels))
        right = self.correct(predict, inputs[order], labels[order])
        owner = owner[order]
        return float(np.mean([right[owner == task].mean() for task in tasks]))

    def predict_incoming(
        self,
        predict: Callable[[torch.Tensor], torch.Tensor],
        plan: ReadPlan,
        batches: int,
        result: StreamMeasurement,
    ) -> None:
        """Score a restored learner on batches it has not seen yet.

        The batches are a regular sample of those delivered between this
        save and the next one. Each prediction is counted for the task its
        example belongs to.

        Args:
            predict: Prediction function of a restored learner.
            plan: The stream's read plan.
            batches: Number of batches observed when the file was written.
            result: The measurement to add to.
        """
        last = min(batches + plan.save_every, self.stream.n_batches)
        if last <= batches:
            return
        count = min(plan.online_batches, last - batches)
        chosen = sorted({int(i) for i in np.linspace(batches, last - 1, count)})
        wanted = set(plan.current)
        parts = [self.stream.batch(index) for index in chosen]
        tasks = np.concatenate([self.stream.tasks_of_batch(i) for i in chosen])
        right = self.correct(
            predict, torch.cat([p[0] for p in parts]), torch.cat([p[1] for p in parts])
        )
        for task in np.unique(tasks):
            if int(task) not in wanted:
                continue
            counts = result.online_counts.setdefault(int(task), [0, 0])
            counts[0] += int(right[tasks == task].sum())
            counts[1] += int((tasks == task).sum())
            result.current_task_accuracy[int(task)] = counts[0] / counts[1]

    def read(
        self, path: Path, plan: ReadPlan, batches: int, result: StreamMeasurement
    ) -> None:
        """Record a save's size and take the measurements planned at it.

        Args:
            path: The file save() wrote after batches batches.
            plan: The stream's read plan.
            batches: Number of batches observed when the file was written.
            result: The measurement to add to.

        Raises:
            CheckpointError: The file exceeds the state allowance, or a
                learner restored from it does not predict as required.
        """
        size = path.stat().st_size if path.is_file() else 0
        result.largest_checkpoint_bytes = max(result.largest_checkpoint_bytes, size)
        if size > self.spec.state_limit_bytes:
            raise CheckpointError(
                f"Checkpoint is {size} bytes; the allowance is {self.spec.state_limit_bytes}"
            )
        predict = self.open_saved(path)
        self.predict_incoming(predict, plan, batches, result)
        if batches in plan.earlier:
            result.earlier_task_accuracy.append(
                (
                    batches,
                    self.earlier_accuracy(predict, plan.earlier[batches], batches),
                )
            )


def run_stream(
    make_learner: Callable[[StreamSpec, int], LearnerLike],
    load_learner: Callable[[Path, StreamSpec], LearnerLike],
    stream: Stream,
    work_dir: Path,
    device: str = "cuda",
    seed: int = 0,
    current_tasks: Sequence[int] | None = None,
    reload_every_saves: int = 0,
) -> StreamMeasurement:
    """Run a learner over a whole stream in this process and measure it.

    The learner is saved on a regular grid of batch counts. Every prediction
    that is measured comes from a second learner restored from the saved
    file, never from the live one.

    Args:
        make_learner: Creates a learner from a specification and a seed.
        load_learner: Restores a learner from a saved file.
        stream: The stream to observe.
        work_dir: Existing directory for the saved file.
        device: Torch device string for the learner and the measurement.
        seed: Seed passed to make_learner.
        current_tasks: Tasks whose accuracy on incoming examples is reported.
            Defaults to every task that has more than one class.
        reload_every_saves: If positive, the learner is discarded and restored
            from its file after every that many saves.

    Returns:
        The measurements. Raises CheckpointError if a saved file exceeds the
        state allowance or a restored learner does not predict as required.
    """
    spec = spec_for(stream, device)
    if current_tasks is None:
        current_tasks = stream.measured_tasks
    plan = plan_reads(stream, current_tasks)
    points = set(save_points(plan, stream.n_batches))
    result = StreamMeasurement(
        time_limit_seconds=spec.time_limit_seconds,
        state_limit_bytes=spec.state_limit_bytes,
    )

    def open_saved(saved: Path) -> Callable[[torch.Tensor], torch.Tensor]:
        restored = load_learner(saved, spec)

        def predict(inputs: torch.Tensor) -> torch.Tensor:
            started = time.perf_counter()
            with torch.no_grad():
                scores = restored.predict(inputs.to(device))
            result.observe_seconds += time.perf_counter() - started
            return scores

        return predict

    reader = SavedReader(stream, spec, open_saved)
    path = work_dir / "learner.pt"
    learner = make_learner(spec, seed)
    learner.save(path)
    reader.read(path, plan, 0, result)
    saves = 0
    for count, (inputs, labels) in enumerate(stream.batches(), start=1):
        inputs, labels = inputs.to(device), labels.to(device)
        started = time.perf_counter()
        learner.observe(inputs, labels)
        result.observe_seconds += time.perf_counter() - started
        if count in points:
            learner.save(path)
            saves += 1
            reader.read(path, plan, count, result)
            if reload_every_saves and saves % reload_every_saves == 0:
                learner = load_learner(path, spec)
    return result
