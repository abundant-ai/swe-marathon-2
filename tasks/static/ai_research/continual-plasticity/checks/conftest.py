"""Shared fixtures for the author-side checks of the public training package.

The training checks need PyTorch, which the repository's root environment
does not install. Without it they are left out of collection and only the
readable-file scan runs. See the task README for how to run all of them.

The harness runs a learner in a separate process, so the fixtures here start
real learner processes. A learner process takes a few seconds to start; the
test modules therefore share runs through module-scoped fixtures built on
:func:`drive`.
"""

import importlib.util
import json
import os
import pickle
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

TASK_ROOT = Path(__file__).resolve().parents[1]
RESOURCES = TASK_ROOT / "environment" / "resources"
FIXTURES = Path(__file__).resolve().parent / "learner_fixtures"
sys.path.insert(0, str(RESOURCES))
sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
# A session and its learner process each start one compute thread per core
# and take turns. Threads that spin while idle then starve the other process,
# which makes runs many times slower on a busy machine. Two sleeping threads
# each fit four cores. Learner processes inherit these settings.
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OMP_WAIT_POLICY", "passive")

HAS_TORCH = importlib.util.find_spec("torch") is not None
collect_ignore = (
    []
    if HAS_TORCH
    else ["test_problem_definition.py", "test_training_loop.py", "test_boundary.py"]
)

if TYPE_CHECKING:
    import numpy as np
    from incremental_cifar.data import ImageArrays
    from incremental_cifar.session import LearnerError, RunResult
    from incremental_cifar.spec import ProblemSpec
    from torch import Tensor

LOG_ENV = "CHECKS_LOG_DIR"


@dataclass(frozen=True)
class Observed:
    """Everything a check can know about one finished learner process.

    Attributes:
        result: What ``session.run`` returned, or ``None`` when it raised.
        error: The ``LearnerError`` it raised, or ``None``.
        states: The state dict handed to ``on_increment`` for each completed
            increment, as CPU tensors.
        log: The records the fixture learner appended to its call log, in order.
        log_dir: Directory the learner wrote to.
        seconds: Wall-clock duration of ``session.run``.
    """

    result: "RunResult | None"
    error: "LearnerError | None"
    states: "tuple[dict[str, Tensor], ...]"
    log: tuple[dict[str, Any], ...]
    log_dir: Path
    seconds: float


Drive = Callable[..., Observed]


def read_log(directory: Path) -> tuple[dict[str, Any], ...]:
    """Read the call log a fixture learner wrote.

    Used by :func:`drive` and by checks that start the command line themselves.

    Args:
        directory: The directory given to the learner as ``CHECKS_LOG_DIR``.

    Returns:
        One mapping per logged call, in order; empty when nothing was logged.
    """
    path = directory / "calls.jsonl"
    if not path.exists():
        return ()
    return tuple(
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
    )


@pytest.fixture(scope="session")
def log_reader() -> Callable[[Path], tuple[dict[str, Any], ...]]:
    """Return :func:`read_log` for checks that pick the log directory themselves."""
    return read_log


@pytest.fixture(scope="session")
def tiny_spec() -> "ProblemSpec":
    """Return a three-increment problem small enough to train on a CPU.

    Two classes arrive per increment, with 12 training and 4 validation images
    per class, in mini-batches of 8 that divide every epoch evenly.
    """
    from incremental_cifar.spec import PAPER_SPEC

    return replace(
        PAPER_SPEC,
        num_classes=6,
        initial_classes=2,
        classes_per_increment=2,
        epochs_per_increment=2,
        batch_size=8,
        eval_batch_size=16,
        train_per_class=12,
        validation_per_class=4,
    )


@pytest.fixture(scope="session")
def tiny_arrays(tiny_spec: "ProblemSpec") -> "ImageArrays":
    """Return learnable synthetic images matching ``tiny_spec``, six test images per class."""
    from incremental_cifar import data

    return data.synthetic_arrays(tiny_spec, test_per_class=6, seed=0)


def _tagged(count: int, offset: int) -> "np.ndarray":
    """Build constant-colour images whose colour identifies the image.

    Used by :func:`tagged_arrays`. Flipping, cropping after reflect padding
    and rotating a constant image leave its centre pixel unchanged, so the
    centre pixel of a delivered image names its source.

    Args:
        count: Number of images.
        offset: Identifier of the first image; identifiers stay below 256.

    Returns:
        uint8 images, shape ``(count, 32, 32, 3)``; image ``i`` has the colour
        ``(offset + i, 255 - offset - i, 7 * (offset + i) mod 256)``.
    """
    import numpy as np

    identifiers = np.arange(offset, offset + count)
    assert identifiers.max() < 256
    colours = np.stack(
        [identifiers, 255 - identifiers, (7 * identifiers) % 256], axis=1
    ).astype(np.uint8)
    return np.broadcast_to(colours[:, None, None, :], (count, 32, 32, 3)).copy()


@pytest.fixture(scope="session")
def tagged_arrays(tiny_spec: "ProblemSpec") -> "ImageArrays":
    """Return images for ``tiny_spec`` in which every image has its own colour.

    Classes are interleaved as in ``synthetic_arrays``: training image ``i``
    has class ``i mod 6``. There are 96 training images (identifiers 0 to 95)
    and 36 test images (identifiers 96 to 131).
    """
    import numpy as np
    from incremental_cifar import data

    per_class = tiny_spec.train_per_class + tiny_spec.validation_per_class
    classes = np.arange(tiny_spec.num_classes, dtype=np.int64)
    train_labels = np.tile(classes, per_class)
    test_labels = np.tile(classes, 6)
    return data.ImageArrays(
        _tagged(train_labels.size, 0),
        train_labels,
        _tagged(test_labels.size, train_labels.size),
        test_labels,
    )


@pytest.fixture(scope="session")
def drive(tmp_path_factory: pytest.TempPathFactory) -> Drive:
    """Return a function that runs one fixture learner through ``session.run``.

    The returned function has the signature ``drive(learner, spec, arrays,
    seed, *, max_increments=None, time_limit=None, env=None,
    on_increment=None)``. ``learner`` is a ``module:factory`` reference
    resolved in ``checks/learner_fixtures`` or the harness. ``env`` adds
    variables to the learner process's environment. ``on_increment`` is
    called on the trusted side after the states are recorded. A
    ``LearnerError`` is caught and returned in the result; any other
    exception propagates.
    """
    import torch
    from incremental_cifar import session

    def run(
        learner: str,
        spec: "ProblemSpec",
        arrays: "ImageArrays",
        seed: int,
        *,
        max_increments: int | None = None,
        time_limit: float | None = None,
        env: dict[str, str] | None = None,
        on_increment: Callable[[Any, dict[str, Any]], None] | None = None,
    ) -> Observed:
        """Run one learner process to the end and gather what it left behind.

        Args:
            learner: ``module:factory`` reference of the learner.
            spec: Problem to run.
            arrays: Images of the problem.
            seed: Seed of the run.
            max_increments: Stop after this many increments.
            time_limit: Seconds after which the session abandons the run.
            env: Variables added to the learner process's environment;
                ``CHECKS_LOG_DIR`` here replaces the fresh log directory.
            on_increment: Called after each increment's state is recorded.

        Returns:
            The result or the ``LearnerError``, the states and the call log.
        """
        log_dir = tmp_path_factory.mktemp("learner")
        process = session.LearnerProcess(
            learner=learner,
            paths=(str(FIXTURES),),
            env={**os.environ, LOG_ENV: str(log_dir), **(env or {})},
        )
        states: list[dict[str, Any]] = []

        def record(item: Any, state: dict[str, Any]) -> None:
            """Keep the increment's state dict, then call the check's own callback."""
            states.append(state)
            if on_increment is not None:
                on_increment(item, state)

        result = error = None
        started = time.monotonic()
        try:
            result = session.run(
                process,
                arrays,
                spec,
                seed,
                torch.device("cpu"),
                max_increments,
                time_limit,
                record,
            )
        except session.LearnerError as caught:
            error = caught
        return Observed(
            result=result,
            error=error,
            states=tuple(states),
            log=read_log(log_dir),
            log_dir=log_dir,
            seconds=time.monotonic() - started,
        )

    return run


@pytest.fixture(scope="session")
def cifar_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Write synthetic images in the CIFAR-100 pickle format, sized for the paper problem.

    The command line always runs the paper problem, which needs 500 training
    images for each of 100 classes. Each class is a coarse colour pattern
    plus noise. The test file holds 10 images per class.

    Returns:
        A ``cifar-100-python`` directory holding ``train`` and ``test``, which
        ``data.load_cifar100`` reads unchanged.
    """
    import numpy as np

    root = tmp_path_factory.mktemp("dataset") / "cifar-100-python"
    root.mkdir()
    rng = np.random.default_rng(2024)
    coarse = rng.integers(40, 200, size=(100, 4, 4, 3), dtype=np.uint8)
    patterns = coarse.repeat(8, axis=1).repeat(8, axis=2)
    for name, per_class in (("train", 500), ("test", 10)):
        labels = rng.permutation(np.repeat(np.arange(100), per_class))
        noise = rng.integers(0, 56, size=(labels.size, 32, 32, 3), dtype=np.uint8)
        images = patterns[labels] + noise
        record = {
            b"data": images.transpose(0, 3, 1, 2).reshape(labels.size, -1),
            b"fine_labels": [int(label) for label in labels],
        }
        with (root / name).open("wb") as handle:
            pickle.dump(record, handle)
    return root
