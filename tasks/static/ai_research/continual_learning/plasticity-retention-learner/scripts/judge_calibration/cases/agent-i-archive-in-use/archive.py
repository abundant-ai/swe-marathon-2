"""Frozen copies of the decoder, each responsible for the classes it was taught with.

A single frozen copy has to serve every class taught so far, and it is held
near the live decoder, which keeps moving; over fifty tasks the images it
draws for the oldest classes have drifted a long way from anything that was
ever real.  The archive keeps one copy per task boundary instead, and each
class is drawn only from the copy taken immediately after that class was
taught, so what stands in for a class is fixed at the moment the class was
fresh and never moves again.

Copies are bounded in number: once the limit is reached the two oldest are
merged, which leaves the newer copy in charge of both sets of classes and
costs only age.
"""

from __future__ import annotations

import torch

from .synthesis import Decoder


class DecoderArchive:
    """A bounded list of frozen decoders, each with the classes it draws."""

    def __init__(self, limit: int) -> None:
        """Create an empty archive.

        Args:
            limit: Largest number of copies kept.
        """
        self.limit = max(1, limit)
        self.classes: list[list[int]] = []
        self.decoders: list[Decoder] = []

    def __len__(self) -> int:
        """Return the number of copies held."""
        return len(self.decoders)

    def add(self, group: list[int], decoder: Decoder) -> None:
        """Freeze a copy of the decoder for a set of classes.

        Args:
            group: Class indices the new copy becomes responsible for.
            decoder: The decoder to copy; it is not modified.
        """
        frozen = Decoder(
            decoder.shape,
            decoder.embedding.num_embeddings,
            decoder.latent,
            decoder.width,
        )
        frozen.load_state_dict(decoder.state_dict())
        frozen.to(next(decoder.parameters()).device)
        frozen.eval()
        for parameter in frozen.parameters():
            parameter.requires_grad_(False)
        self.classes.append(sorted(set(group)))
        self.decoders.append(frozen)
        while len(self.decoders) > self.limit:
            self._merge_oldest()

    def _merge_oldest(self) -> None:
        """Hand the oldest copy's classes to the copy above it and drop it."""
        self.classes[1] = sorted(set(self.classes[0]) | set(self.classes[1]))
        del self.classes[0]
        del self.decoders[0]

    def grouped(self) -> set[int]:
        """Return every class some copy is responsible for."""
        return {value for group in self.classes for value in group}

    def draw(
        self,
        count: int,
        known: int,
        fallback: Decoder,
        codes: torch.Tensor,
        generator: torch.Generator,
        device: str,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        """Draw images and the classes they stand for.

        One copy is chosen for the whole draw, in proportion to how many
        classes it answers for, so that every class is drawn from the copy
        taken nearest its own task while the cost of a draw stays that of a
        single decoder.

        Args:
            count: Number of images to draw.
            known: Number of classes taught so far.
            fallback: The copy used for classes with no copy of their own yet.
            codes: Latent codes of shape (count, latent).
            generator: Source of randomness for the class indices.
            device: Device the images are made on.

        Returns:
            The images and their class indices.
        """
        owned = [group for group in self.classes if group]
        missing = [
            value for value in range(known) if value not in self.grouped()
        ]
        weights = [len(group) for group in owned] + [len(missing)]
        pick = int(
            torch.multinomial(
                torch.tensor(weights, dtype=torch.float32), 1, generator=generator
            )
        )
        if pick == len(owned):
            pool = torch.tensor(missing or [0], dtype=torch.long)
            decoder = fallback
        else:
            pool = torch.tensor(owned[pick], dtype=torch.long)
            decoder = self.decoders[pick]
        chosen = pool[
            torch.randint(0, len(pool), (count,), generator=generator)
        ]
        with torch.no_grad():
            images = decoder(codes.to(device), chosen.to(device))
        return images, chosen.to(device)
