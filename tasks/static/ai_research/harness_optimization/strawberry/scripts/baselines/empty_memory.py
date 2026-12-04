"""Author-only memory baseline that stores nothing and recalls nothing.

Used by scripts/weekly.py to measure the assistant with no memory. It is not
shipped to the candidate: the development image has an empty /app/strawberry/.
"""

from pathlib import Path

from strawberry_sdk import MemoryContext, ObservationBatch, RecallRequest


class MemoryStore:
    """Implement storage and recall for returning users."""

    def __init__(self, state_dir: Path) -> None:
        """Open this worker's persistent directory.

        Args:
            state_dir: Directory available across visits and process restarts.
        """
        self.state_dir = state_dir

    def observe(self, batch: ObservationBatch) -> None:
        """Receive the visible record after a visit closes.

        Args:
            batch: Ordered events and the stable delivery identifier.
        """
        return

    def recall(self, request: RecallRequest) -> MemoryContext:
        """Select memories for the current question.

        Args:
            request: The current user's visible conversation and token budget.
        Returns:
            Text to supply to the assistant.
        """
        return MemoryContext(text="")
