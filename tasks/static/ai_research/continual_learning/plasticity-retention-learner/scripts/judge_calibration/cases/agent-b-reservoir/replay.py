"""Sample storage: a reservoir of past examples held as uint8 images.

The checkpoint allowance is tight, so examples are kept as uint8 (the layout
the stream delivers, scaled by 255) and only turned into float32 batches when
they are replayed.  The reservoir lives on the stream's device so that
replaying costs one gather and no host round-trip; the copies written into a
checkpoint are moved to the host then.

Storage is a textbook reservoir, which keeps a uniform sample of every
example ever observed and therefore stays roughly balanced across classes
without knowing where tasks begin or end.
"""

from __future__ import annotations

import torch


def _last_occurrence(slots: torch.Tensor) -> torch.Tensor:
    """Return positions of the last occurrence of each distinct slot.

    Duplicate slots would make the write order, and with it the reservoir's
    contents, depend on the device's scatter implementation.  Keeping only
    the last write makes the update deterministic.

    Args:
        slots: Slot indices, possibly with repeats.

    Returns:
        Positions into ``slots`` to keep, sorted.
    """
    last: dict[int, int] = {}
    for position, slot in enumerate(slots.tolist()):
        last[slot] = position
    return torch.tensor(sorted(last.values()), dtype=torch.long)


class ReplayBuffer:
    """A fixed-capacity reservoir of observed examples.

    Attributes:
        capacity: Number of examples the reservoir holds.
        input_shape: Shape of one example.
    """

    def __init__(
        self,
        capacity: int,
        input_shape: tuple[int, int, int],
        generator: torch.Generator,
        device: str,
    ) -> None:
        """Allocate an empty reservoir.

        Args:
            capacity: Number of examples to keep.
            input_shape: Channels, height, and width of one example.
            generator: Source of randomness for the replacement decisions.
            device: Device the reservoir lives on.
        """
        self.capacity = int(capacity)
        self.input_shape = tuple(int(size) for size in input_shape)
        self.device = device
        self.generator = generator
        self.inputs = torch.zeros(
            (self.capacity, *self.input_shape), dtype=torch.uint8, device=device
        )
        self.labels = torch.zeros((self.capacity,), dtype=torch.int64, device=device)
        self.filled = 0
        self.seen = 0

    def __len__(self) -> int:
        """Return how many examples the reservoir currently holds."""
        return self.filled

    @torch.no_grad()
    def add(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Offer one observed mini-batch to the reservoir.

        Each example replaces a uniformly chosen slot of the first ``seen+1``
        slots, which keeps the contents a uniform sample of the stream.

        Args:
            inputs: Float32 inputs in [0, 1], shape (batch, C, H, W).
            labels: Int64 output-unit indices, shape (batch,).
        """
        batch = int(inputs.shape[0])
        stored = (inputs.detach().clamp_(0.0, 1.0) * 255.0).round_().to(torch.uint8)
        draws = torch.rand(batch, generator=self.generator)
        positions = torch.arange(self.seen, self.seen + batch, dtype=torch.float32)
        candidates = (draws * (positions + 1.0)).to(torch.int64)
        slots = torch.zeros(batch, dtype=torch.int64)
        taken = torch.zeros(batch, dtype=torch.bool)
        free = min(batch, self.capacity - self.filled)
        if free > 0:
            slots[:free] = torch.arange(self.filled, self.filled + free)
            taken[:free] = True
        if free < batch:
            rest = candidates[free:]
            slots[free:] = rest
            taken[free:] = rest < self.capacity
        self.filled = min(self.capacity, self.filled + free)
        chosen = torch.nonzero(taken).reshape(-1)
        slots = slots[chosen]
        keep = _last_occurrence(slots)
        source = chosen[keep].to(self.device)
        target = slots[keep].to(self.device)
        self.inputs[target] = stored[source]
        self.labels[target] = labels.detach().to(torch.int64).reshape(-1)[source]
        self.seen += batch

    @torch.no_grad()
    def sample(
        self, count: int, generator: torch.Generator
    ) -> tuple[torch.Tensor, torch.Tensor] | None:
        """Draw examples to replay.

        Args:
            count: Number of examples wanted.
            generator: Source of randomness for the draw.

        Returns:
            Float32 inputs in [0, 1] of shape (count, C, H, W) and int64
            labels, or None when the reservoir holds fewer than ``count``.
        """
        if self.filled < count:
            return None
        index = torch.randint(0, self.filled, (count,), generator=generator)
        index = index.to(self.device)
        inputs = self.inputs[index].to(torch.float32).div_(255.0)
        return inputs, self.labels[index]

    def state_dict(self) -> dict[str, torch.Tensor | int]:
        """Return the reservoir as plain values a checkpoint can hold."""
        return {
            "inputs": self.inputs[: self.filled].detach().cpu().clone(),
            "labels": self.labels[: self.filled].detach().cpu().clone(),
            "filled": int(self.filled),
            "seen": int(self.seen),
        }

    def load_state_dict(self, saved: dict) -> None:
        """Restore the reservoir from a checkpoint entry.

        Args:
            saved: A dict written by :meth:`state_dict`.
        """
        self.filled = min(int(saved["filled"]), self.capacity)
        self.seen = int(saved["seen"])
        self.inputs[: self.filled] = saved["inputs"][: self.filled].to(self.device)
        self.labels[: self.filled] = saved["labels"][: self.filled].to(self.device)

    def payload_bytes(self) -> int:
        """Return the bytes the reservoir occupies in a checkpoint."""
        element = 1
        for size in self.input_shape:
            element *= int(size)
        return self.filled * (element + 8)
