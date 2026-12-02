"""Fixture learner: keeps a file in the directory ``tempfile`` gives it.

What it found is printed to standard error as one ``TEMPFILE`` line of JSON,
which the check reads from the report's log tail.
"""

import json
import os
import sys
import tempfile

from incremental_cifar.baselines import SgdConfig, SgdLearner
from incremental_cifar.learner import RunContext
from incremental_cifar.resnet import ResNet18


class TempfileLearner(SgdLearner):
    """The base system that writes and reads back temporary files."""

    def setup(self, net: ResNet18, context: RunContext) -> None:
        """Write through every ``tempfile`` entry point, then set up.

        Args:
            net: The run's network.
            context: The run's context.

        Raises:
            OSError: The temporary directory cannot be written.
        """
        directory = tempfile.gettempdir()
        with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
            handle.write(b"kept between steps")
            self.kept = handle.name
        with tempfile.TemporaryDirectory() as scratch:
            inner = os.path.join(scratch, "inner.txt")
            with open(inner, "w", encoding="utf-8") as handle:
                handle.write("x")
        report = {
            "directory": directory,
            "kept": self.kept,
            "leftovers": sorted(os.listdir(directory)),
            "uid": os.getuid(),
        }
        print("TEMPFILE " + json.dumps(report), file=sys.stderr, flush=True)
        super().setup(net, context)

    def end_increment(self) -> None:
        """Read the kept file back before finishing the increment.

        Raises:
            RuntimeError: The file no longer holds what ``setup`` wrote.
        """
        with open(self.kept, "rb") as handle:
            if handle.read() != b"kept between steps":
                raise RuntimeError("the temporary file changed")
        super().end_increment()


def make_learner() -> TempfileLearner:
    """Return the learner that uses temporary files."""
    return TempfileLearner(SgdConfig())
