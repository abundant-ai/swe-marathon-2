"""Shared fixtures for the author-side checks of the public training package.

The training checks need PyTorch, which the repository's root environment
does not install. Without it they are left out of collection and only the
readable-file scan runs. See the task README for how to run all of them.
"""

import importlib.util
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

TASK_ROOT = Path(__file__).resolve().parents[1]
RESOURCES = TASK_ROOT / "environment" / "resources"
sys.path.insert(0, str(RESOURCES))

HAS_TORCH = importlib.util.find_spec("torch") is not None
collect_ignore = (
    [] if HAS_TORCH else ["test_problem_definition.py", "test_training_loop.py"]
)

if TYPE_CHECKING:
    from incremental_cifar.data import ImageArrays
    from incremental_cifar.spec import ProblemSpec


@pytest.fixture(scope="session")
def tiny_spec() -> "ProblemSpec":
    """Return a three-increment problem small enough to train on a CPU."""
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
    """Return synthetic images matching ``tiny_spec`` with six test images per class."""
    from incremental_cifar import data

    return data.synthetic_arrays(tiny_spec, test_per_class=6, seed=0)
