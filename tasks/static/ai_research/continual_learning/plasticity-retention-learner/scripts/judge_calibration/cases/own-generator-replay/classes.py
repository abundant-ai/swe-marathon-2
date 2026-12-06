"""Which classes have appeared, and which of them belong to earlier tasks."""

from __future__ import annotations

import torch


class ClassRecord:
    """Tracks the classes seen and notices when a new task begins.

    The stream does not mark task changes. A class that appears for the first
    time after a run of batches without any new class starts a new task; the
    classes seen before that batch become the earlier ones.
    """

    def __init__(self, classes: int, quiet_batches: int) -> None:
        """Start with no class seen.

        Args:
            classes: Number of classes the stream can bring.
            quiet_batches: Batches without a new class after which the next
                new class starts a task.
        """
        self.seen = torch.zeros(classes, dtype=torch.bool)
        self.earlier = torch.zeros(classes, dtype=torch.bool)
        self.quiet_batches = quiet_batches
        self.batches_since_change = quiet_batches + 1

    def note(self, labels: torch.Tensor) -> bool:
        """Record the labels of a batch.

        Args:
            labels: Class indices of the batch.

        Returns:
            True when this batch starts a task that has earlier classes
            before it.
        """
        present = torch.zeros_like(self.seen)
        present[labels.cpu()] = True
        started = False
        if bool((present & ~self.seen).any()):
            if self.batches_since_change > self.quiet_batches and bool(self.seen.any()):
                self.earlier = self.seen.clone()
                self.batches_since_change = 0
                started = True
            self.seen |= present
        self.batches_since_change += 1
        return started

    def state(self) -> dict:
        """Return the record as plain tensors and numbers."""
        return {
            "seen": self.seen,
            "earlier": self.earlier,
            "batches_since_change": self.batches_since_change,
        }

    def restore(self, state: dict) -> None:
        """Take over a record written by state().

        Args:
            state: The dictionary state() returned.
        """
        self.seen = state["seen"].cpu()
        self.earlier = state["earlier"].cpu()
        self.batches_since_change = int(state["batches_since_change"])
