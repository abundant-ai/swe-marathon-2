"""The best-validated state of an increment."""

from dataclasses import dataclass

from torch import Tensor

from learner.controller import ControllerState


@dataclass(frozen=True)
class Checkpoint:
    """Everything the paper's model checkpoint holds, in the trained form.

    Attributes:
        weights: A copy of the network's state dict with the batch-norm
            shifts as SGD left them, not folded.
        controller: The load-balancing shifts and running firing rates,
            which the paper stores as buffers of the same state dict.
    """

    weights: dict[str, Tensor]
    controller: ControllerState


class BestCheckpoint:
    """Remembers the state with the highest validation accuracy so far."""

    def __init__(self) -> None:
        """Start with nothing remembered."""
        self.accuracy = -1.0
        self.checkpoint: Checkpoint | None = None

    def reset(self) -> None:
        """Forget the remembered state, at the start of an increment."""
        self.accuracy = -1.0
        self.checkpoint = None

    def improved(self, accuracy: float) -> bool:
        """Report whether an accuracy beats the remembered one.

        Args:
            accuracy: Validation accuracy of the current state.

        Returns:
            True when it is strictly higher, so the earliest of equal states
            is kept, as the harness's base system does.
        """
        return accuracy > self.accuracy

    def keep(self, accuracy: float, checkpoint: Checkpoint) -> None:
        """Remember a state.

        Args:
            accuracy: Its validation accuracy.
            checkpoint: The state; the caller hands over copies.
        """
        self.accuracy = accuracy
        self.checkpoint = checkpoint
