"""A replay store that keeps the same number of examples of every class.

Class-balanced reservoir sampling (Chrysakis and Moens, ICML 2020), with
images stored at reduced resolution so more of them fit the allowance.
"""

from __future__ import annotations

import torch


class BalancedStore:
    """Fixed-size store of downsampled uint8 images, balanced over classes."""

    def __init__(
        self,
        capacity: int,
        input_shape: tuple[int, int, int],
        side: int,
        n_classes: int,
        device: str,
    ) -> None:
        """Create an empty store.

        Args:
            capacity: Number of examples the store holds.
            input_shape: Channels, height, and width of an input image.
            side: Height and width at which images are kept.
            n_classes: Number of output units.
            device: Device of the stored images.
        """
        self.capacity, self.side, self.shape = capacity, side, input_shape
        self.images = torch.zeros(
            (capacity, input_shape[0], side, side), dtype=torch.uint8, device=device
        )
        self.labels = torch.full((capacity,), -1, dtype=torch.int64)
        self.stored = torch.zeros(n_classes, dtype=torch.int64)
        self.seen = torch.zeros(n_classes, dtype=torch.int64)
        self.size = 0
        self.generator = torch.Generator().manual_seed(0)

    def __len__(self) -> int:
        """Return the number of examples currently stored."""
        return self.size

    def add(self, inputs: torch.Tensor, labels: torch.Tensor) -> None:
        """Offer a mini-batch.

        While there is room every example is kept. Afterwards an example of
        a class that holds fewer slots than the largest class takes a slot
        from the largest class; an example of a largest class replaces one
        of its own with probability stored / seen of that class.
        """
        small = torch.nn.functional.adaptive_avg_pool2d(inputs.detach(), self.side)
        small = (small * 255).round().to(torch.uint8)
        draws = torch.rand(
            len(labels), 2, generator=self.generator, dtype=torch.float64
        )
        targets: list[int] = []
        sources: list[int] = []
        for index, label in enumerate(labels.tolist()):
            self.seen[label] += 1
            if self.size < self.capacity:
                slot = self.size
                self.size += 1
            else:
                largest = int(self.stored.argmax())
                if self.stored[label] < self.stored[largest]:
                    victim = largest
                elif float(draws[index, 0]) < float(self.stored[label]) / float(
                    self.seen[label]
                ):
                    victim = label
                else:
                    continue
                members = torch.nonzero(self.labels == victim).flatten()
                slot = int(members[int(float(draws[index, 1]) * len(members))])
                self.stored[victim] -= 1
            self.labels[slot] = label
            self.stored[label] += 1
            targets.append(slot)
            sources.append(index)
        if targets:
            device = self.images.device
            # A later example of the batch wins a slot an earlier one took.
            self.images[torch.tensor(targets, device=device)] = small[
                torch.tensor(sources, device=device)
            ]

    def sample(self, count: int) -> tuple[torch.Tensor, torch.Tensor]:
        """Draw examples so that every stored class is equally likely.

        Returns:
            Float images in [0, 1] at the input size, and int64 labels, on
            the store's device.
        """
        labels = self.labels[: self.size]
        weights = 1.0 / self.stored[labels].double()
        chosen = torch.multinomial(weights, count, True, generator=self.generator)
        device = self.images.device
        images = self.images[chosen.to(device)].float().div_(255.0)
        if self.side != self.shape[1]:
            images = torch.nn.functional.interpolate(
                images, size=self.shape[1:], mode="bilinear", align_corners=False
            )
        return images, labels[chosen].to(device)

    def state(self) -> dict:
        """Return everything needed to continue, as tensors and ints."""
        return {
            "images": self.images[: self.size].cpu().clone(),
            "labels": self.labels[: self.size].clone(),
            "stored": self.stored.clone(),
            "seen": self.seen.clone(),
            "generator": self.generator.get_state(),
        }

    def restore(self, saved: dict) -> None:
        """Continue from a state() result."""
        self.size = len(saved["labels"])
        self.images[: self.size] = saved["images"].to(self.images.device)
        self.labels[: self.size] = saved["labels"]
        self.stored = saved["stored"].clone()
        self.seen = saved["seen"].clone()
        self.generator.set_state(saved["generator"])
