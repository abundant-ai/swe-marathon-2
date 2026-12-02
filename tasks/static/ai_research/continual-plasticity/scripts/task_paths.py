"""Locations inside the task directory that the author-side scripts share.

Every path is derived from a task root passed by the caller, so checks can
point the scripts at a temporary copy of the task.
"""

from dataclasses import dataclass
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[1]
DATASET_DIRECTORY = "cifar-100-python"
SYSTEMS = (
    "base",
    "retrained",
    "head_resetting",
    "shrink_and_perturb",
    "continual_backprop",
)
# The supplied system whose stored runs set the pass mark, and the one whose
# running time sets the time limit.
PASS_SYSTEM = "continual_backprop"
TIMED_SYSTEM = "base"
PUBLIC_SEEDS = (0, 1, 2, 3, 4)
# The released run length, as the instruction states it. The harness default
# (``TASK_SPEC`` in ``incremental_cifar/spec.py``) is the one setting every
# command, the reference runs and the grader read; the packager compares it
# with this number so that the instruction and the harness cannot drift
# apart. The paper trains 200 epochs per increment (``PAPER_SPEC``).
RELEASE_EPOCHS_PER_INCREMENT = 20


@dataclass(frozen=True)
class TaskPaths:
    """Generated and maintained locations of one task directory.

    Attributes:
        root: The task directory.
        harness: Maintained harness source, shipped in the agent image.
        staged_harness: Generated copy of the harness inside the grader's
            build context.
        public_data: Generated CIFAR-100 directory for the agent image; its
            ``test`` file holds the public half of the test split.
        private_data: Generated CIFAR-100 directory for the grader image; its
            ``test`` file holds the private half.
        public_reference: Reference runs for the public seeds, measured on
            the public half.
        private_root: Root-only grader inputs.
        private_reference: Reference runs of the pass system for the
            evaluation seeds, measured on the private half.
        config: Grader configuration written by ``make_reference_runs.py``.
        experiment: Git-ignored scratch space for downloads and bundles.
    """

    root: Path
    harness: Path
    staged_harness: Path
    public_data: Path
    private_data: Path
    public_reference: Path
    private_root: Path
    private_reference: Path
    config: Path
    experiment: Path


def task_paths(root: Path = TASK_ROOT) -> TaskPaths:
    """Derive every shared location from a task directory.

    Called by each script's command-line adapter, and by the packaging checks
    with a temporary copy of the task. Performs no I/O.

    Args:
        root: The task directory; defaults to the one containing this file.

    Returns:
        The locations, none of which is required to exist yet.
    """
    private = root / "tests" / "private"
    return TaskPaths(
        root=root,
        harness=root / "environment" / "resources" / "incremental_cifar",
        staged_harness=root / "tests" / "harness" / "incremental_cifar",
        public_data=root / "environment" / "data" / DATASET_DIRECTORY,
        private_data=private / "data" / DATASET_DIRECTORY,
        public_reference=root / "environment" / "resources" / "reference_runs",
        private_root=private,
        private_reference=private / "reference",
        config=private / "config.json",
        experiment=root / "experiment",
    )
