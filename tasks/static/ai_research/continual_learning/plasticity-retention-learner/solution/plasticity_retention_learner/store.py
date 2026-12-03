"""A fixed-size reservoir of observed examples, stored as uint8 images."""

from __future__ import annotations

import torch


class Reservoir:
    """Keeps a uniform random sample of every example seen so far."""

    def __init__(self, capacity: int, input_shape: tuple[int, int, int]) -> None:
        """Create an empty store.

        Args:
            capacity: Largest number of examples kept.
            input_shape: Channels, height, and width of one image.
        """
        self.capacity = capacity
        self.images = torch.zeros((capacity, *input_shape), dtype=torch.uint8)
        self.labels = torch.zeros(capacity, dtype=torch.int64)
        self.seen = 0
        self.generator = torch.Generator().manual_seed(0)

    def __len__(self) -> int:
        """Return the number of examples currently stored."""
        return min(self.seen, self.capacity)

    def add(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Offer a mini-batch to the reservoir.

        Args:
            inputs: Float images in [0, 1], shape (batch, C, H, W), any device.
            labels: Their int64 labels.
        """
        if self.capacity == 0:
            return
        images = (inputs.detach().cpu() * 255).round().to(torch.uint8)
        kept = labels.detach().cpu()
        for index in range(len(kept)):
            if self.seen < self.capacity:
                slot = self.seen
            else:
                slot = int(torch.randint(self.seen + 1, (1,), generator=self.generator))
            if slot < self.capacity:
                self.images[slot] = images[index]
                self.labels[slot] = kept[index]
            self.seen += 1

    def sample(self, count: int, device: str) -> tuple[torch.Tensor, torch.Tensor]:
        """Draw stored examples uniformly with replacement.

        Args:
            count: Number of examples to draw. The store must not be empty.
            device: Device for the returned tensors.

        Returns:
            Float images in [0, 1] and int64 labels.
        """
        chosen = torch.randint(len(self), (count,), generator=self.generator)
        images = self.images[chosen].to(device).float().div_(255.0)
        return images, self.labels[chosen].to(device)

    def state(self) -> dict[str, torch.Tensor | int]:
        """Return everything needed to restore the store, as tensors and ints."""
        return {
            "images": self.images[: len(self)].clone(),
            "labels": self.labels[: len(self)].clone(),
            "seen": self.seen,
            "generator": self.generator.get_state(),
        }

    def restore(self, state: dict[str, torch.Tensor | int]) -> None:
        """Restore the store from the value state() returned."""
        count = len(state["labels"])
        self.images[:count] = state["images"]
        self.labels[:count] = state["labels"]
        self.seen = int(state["seen"])
        self.generator.set_state(state["generator"])
