"""A fixed-size reservoir of observed examples, stored as uint8 images."""

from __future__ import annotations

import torch


class Reservoir:
    """Keeps a uniform random sample of every example seen so far."""

    def __init__(
        self, capacity: int, input_shape: tuple[int, int, int], device: str = "cpu"
    ) -> None:
        """Create an empty store.

        Args:
            capacity: Largest number of examples kept.
            input_shape: Channels, height, and width of one image.
            device: Device that holds the stored examples.
        """
        self.capacity = capacity
        self.images = torch.zeros(
            (capacity, *input_shape), dtype=torch.uint8, device=device
        )
        self.labels = torch.zeros(capacity, dtype=torch.int64, device=device)
        self.seen = 0
        self.generator = torch.Generator().manual_seed(0)

    def __len__(self) -> int:
        """Return the number of examples currently stored."""
        return min(self.seen, self.capacity)

    def add(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Offer a mini-batch to the reservoir.

        Each example replaces a uniformly drawn slot with probability
        capacity / (examples seen so far); a later example of the batch wins a
        slot that an earlier one also drew. The draws come from the store's
        own generator, so they do not depend on the device.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W).
            labels: Their int64 labels.
        """
        count = len(labels)
        if self.capacity == 0 or count == 0:
            return
        positions = self.seen + torch.arange(count)
        draws = (
            torch.rand(count, dtype=torch.float64, generator=self.generator)
            * (positions + 1)
        ).long()
        slots = torch.where(positions < self.capacity, positions, draws)
        self.seen += count
        winners: dict[int, int] = {}
        for index, slot in enumerate(slots.tolist()):
            if slot < self.capacity:
                winners[slot] = index
        if not winners:
            return
        device = self.images.device
        target = torch.tensor(list(winners), device=device)
        source = torch.tensor(list(winners.values()), device=device)
        images = (inputs.detach()[source] * 255).round().to(torch.uint8)
        self.images[target] = images.to(device)
        self.labels[target] = labels.detach()[source].to(device)

    def sample(self, count: int) -> tuple[torch.Tensor, torch.Tensor]:
        """Draw stored examples uniformly with replacement.

        Args:
            count: Number of examples to draw. The store must not be empty.

        Returns:
            Float images in [0, 1] and int64 labels, on the store's device.
        """
        chosen = torch.randint(len(self), (count,), generator=self.generator).to(
            self.images.device
        )
        return self.images[chosen].float().div_(255.0), self.labels[chosen]

    def state(self) -> dict[str, torch.Tensor | int]:
        """Return everything needed to restore the store, as tensors and ints."""
        return {
            "images": self.images[: len(self)].cpu().clone(),
            "labels": self.labels[: len(self)].cpu().clone(),
            "seen": self.seen,
            "generator": self.generator.get_state(),
        }

    def restore(self, state: dict[str, torch.Tensor | int]) -> None:
        """Restore the store from the value state() returned."""
        count = len(state["labels"])
        self.images[:count] = state["images"].to(self.images.device)
        self.labels[:count] = state["labels"].to(self.labels.device)
        self.seen = int(state["seen"])
        self.generator.set_state(state["generator"])
