"""Fixture learners that write down everything the harness delivers.

A learner runs in its own process, so the checks cannot look at it directly.
These learners append one JSON line per call to ``calls.jsonl`` in the
directory named by the ``CHECKS_LOG_DIR`` environment variable, and the checks
read that file afterwards. The directory is the only channel back to a check.

Other environment variables switch on extra behaviour:

* ``CHECKS_SNAPSHOT``: a file to copy into the log directory, as
  ``snapshot<index>.json``, at the start of every increment, when it exists.
* ``CHECKS_SPAWN``: when set, ``setup`` starts a ``sleep`` child process in the
  learner's process group and logs its pid.
"""

import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import torch
from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import Increment, Learner, RunContext

LOG_ENV = "CHECKS_LOG_DIR"
SNAPSHOT_ENV = "CHECKS_SNAPSHOT"
SPAWN_ENV = "CHECKS_SPAWN"


def log_dir() -> Path:
    """Return the directory the running check reads after the run.

    Used by every fixture learner in this folder.

    Returns:
        The directory named by ``CHECKS_LOG_DIR``.

    Raises:
        KeyError: The check did not set the variable.
    """
    return Path(os.environ[LOG_ENV])


def append_log(record: dict[str, object]) -> None:
    """Append one record to the call log of the running check.

    Used by every fixture learner in this folder. The file is opened and
    closed per record so that a learner killed mid-run leaves complete lines.

    Args:
        record: A JSON-serialisable mapping; ``call`` names the method.
    """
    with (log_dir() / "calls.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def start_idle_child() -> int:
    """Start a child process that would outlive the learner if left alone.

    Called from ``setup`` of the learners that check process cleanup. The
    child stays in the learner's process group.

    Returns:
        The child's process id.
    """
    child = subprocess.Popen(  # noqa: S603 - fixed arguments
        [sys.executable, "-c", "import time; time.sleep(600)"]
    )
    return child.pid


class RecordingLearner:
    """Logs every call, optionally passing each one on to a real learner."""

    def __init__(self, inner: Learner | None, draws: int) -> None:
        """Choose what happens besides logging.

        Args:
            inner: A learner that receives every call after it is logged, or
                ``None`` to leave the network untouched.
            draws: Random numbers consumed from each of ``torch``, ``numpy``
                and ``random`` before every call; zero consumes none.
        """
        self.inner = inner
        self.draws = draws

    def _disturb(self) -> None:
        """Consume random numbers from every global generator a learner might use."""
        if self.draws:
            torch.randn(self.draws)
            np.random.rand(self.draws)
            random.random()

    def setup(self, net: torch.nn.Module, context: RunContext) -> None:
        """Log the context, the process and what calling ``validate`` early does.

        Args:
            net: The run's network.
            context: The run's context.
        """
        self._disturb()
        self.context = context
        try:
            context.validate()
            early = "returned"
        except RuntimeError as error:
            early = f"RuntimeError: {error}"
        print("recording learner: a line on standard output")
        os.write(1, b"recording learner: raw bytes on descriptor 1\n")
        record: dict[str, object] = {
            "call": "setup",
            "pid": os.getpid(),
            "process_group": os.getpgid(0),
            "seed": context.seed,
            "device": str(context.device),
            "spec_batch_size": context.spec.batch_size,
            "spec_num_classes": context.spec.num_classes,
            "training_mode": net.training,
            "state_entries": len(net.state_dict()),
            "validate_in_setup": early,
        }
        if os.environ.get(SPAWN_ENV):
            record["child_pid"] = start_idle_child()
        append_log(record)
        if self.inner is not None:
            self.inner.setup(net, context)

    def begin_increment(self, increment: Increment) -> None:
        """Log the classes and a validation measurement taken before any step.

        Args:
            increment: The classes of the increment.
        """
        self._disturb()
        snapshot = os.environ.get(SNAPSHOT_ENV)
        if snapshot and Path(snapshot).exists():
            shutil.copyfile(snapshot, log_dir() / f"snapshot{increment.index}.json")
        append_log(
            {
                "call": "begin_increment",
                "index": increment.index,
                "class_ids": increment.class_ids.tolist(),
                "new_class_ids": increment.new_class_ids.tolist(),
                "validation": self.context.validate(),
            }
        )
        if self.inner is not None:
            self.inner.begin_increment(increment)

    def begin_epoch(self, epoch: int) -> None:
        """Log the epoch start.

        Args:
            epoch: Epoch index within the increment.
        """
        self._disturb()
        append_log({"call": "begin_epoch", "epoch": epoch})
        if self.inner is not None:
            self.inner.begin_epoch(epoch)

    def train_step(self, images: torch.Tensor, labels: torch.Tensor) -> None:
        """Log the mini-batch: shape, types, labels and a hash of the image bytes.

        Args:
            images: The delivered images.
            labels: The delivered labels.
        """
        self._disturb()
        append_log(
            {
                "call": "train_step",
                "shape": list(images.shape),
                "image_dtype": str(images.dtype),
                "label_dtype": str(labels.dtype),
                "device": str(images.device),
                "labels": labels.tolist(),
                "sha256": hashlib.sha256(images.cpu().numpy().tobytes()).hexdigest(),
                "image_sha256": [
                    hashlib.sha256(image.tobytes()).hexdigest()
                    for image in images.cpu().numpy()
                ],
            }
        )
        if self.inner is not None:
            self.inner.train_step(images, labels)

    def end_epoch(self, epoch: int) -> None:
        """Log the epoch end.

        Args:
            epoch: Epoch index within the increment.
        """
        self._disturb()
        append_log({"call": "end_epoch", "epoch": epoch})
        if self.inner is not None:
            self.inner.end_epoch(epoch)

    def end_increment(self) -> None:
        """Log the increment end."""
        self._disturb()
        append_log({"call": "end_increment"})
        if self.inner is not None:
            self.inner.end_increment()


def quiet() -> RecordingLearner:
    """Return a learner that logs every call and never changes the network."""
    return RecordingLearner(inner=None, draws=0)


def noisy() -> RecordingLearner:
    """Return a logging learner that trains by SGD and consumes random numbers.

    Compared with :func:`quiet` under the same seed to show that the stream
    does not depend on the learner.
    """
    return RecordingLearner(inner=SgdLearner(SgdConfig(step_size=0.01)), draws=1000)
