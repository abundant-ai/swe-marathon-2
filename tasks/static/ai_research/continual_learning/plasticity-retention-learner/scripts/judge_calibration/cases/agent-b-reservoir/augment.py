"""Data augmentation applied to the batches the learner trains on.

The stream is small (2,250 training images per task) and is drawn from many
times over, so a network that is allowed to can simply memorise it.  Random
flips and crops make the examples the learner fits differ from the clean
examples the stream's held-out sets hold, which is what makes replayed
examples keep paying off.  The stream itself is never modified.
"""

from __future__ import annotations

import torch
import torch.nn.functional as functional


class Augmenter:
    """Random horizontal flips and small random translations.

    Attributes:
        padding: Pixels of translation available in each direction.
        flip: Whether horizontal flips are applied.
    """

    def __init__(
        self,
        padding: int,
        flip: bool,
        generator: torch.Generator,
        device: str,
        probability: float = 1.0,
    ) -> None:
        """Prepare the index grids shared by every call.

        Args:
            padding: Pixels of translation; zero disables cropping.
            flip: Whether to flip images horizontally at random.
            generator: Source of randomness, saved with the checkpoint.
            device: Device the augmented batches live on.
        """
        self.padding = int(padding)
        self.probability = float(probability)
        self.flip = bool(flip)
        self.generator = generator
        self.device = device
        self._rows: torch.Tensor | None = None
        self._columns: torch.Tensor | None = None
        self._shape: tuple[int, int, int] | None = None

    def __call__(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return an augmented copy of a batch of images.

        Args:
            inputs: Float32 images in [0, 1], shape (batch, C, H, W).

        Returns:
            Images of the same shape.
        """
        batch, _, height, width = inputs.shape
        pad = self.padding
        if pad <= 0 and not self.flip:
            return inputs
        out = inputs
        chosen = torch.rand(batch, generator=self.generator, device="cpu")
        if self.probability < 1.0:
            chosen = chosen < self.probability
        else:
            chosen = chosen >= 0.0
        if self.flip:
            mask = chosen & (
                torch.rand(batch, generator=self.generator, device="cpu") < 0.5
            )
            if bool(mask.any()):
                selected = mask.to(inputs.device)
                out = out.clone()
                out[selected] = torch.flip(out[selected], dims=[3])
        if pad <= 0:
            return out
        padded = functional.pad(out, (pad, pad, pad, pad))
        self._prepare(height, width, out.device)
        offsets_x = torch.randint(
            0, 2 * pad + 1, (batch,), generator=self.generator, device="cpu"
        ).to(out.device)
        offsets_y = torch.randint(
            0, 2 * pad + 1, (batch,), generator=self.generator, device="cpu"
        ).to(out.device)
        keep = chosen.to(out.device)
        offsets_x = torch.where(keep, offsets_x, torch.full_like(offsets_x, pad))
        offsets_y = torch.where(keep, offsets_y, torch.full_like(offsets_y, pad))
        rows = self._rows + offsets_y.reshape(batch, 1)
        columns = self._columns + offsets_x.reshape(batch, 1)
        index = torch.arange(batch, device=out.device).reshape(batch, 1, 1)
        gathered = padded[index, :, rows.unsqueeze(2), columns.unsqueeze(1)]
        return gathered.permute(0, 3, 1, 2).contiguous()

    def _prepare(self, height: int, width: int, device: torch.device) -> None:
        """Cache the index grids for one image shape."""
        shape = (height, width, str(device))
        if self._shape == shape and self._rows is not None:
            return
        self._rows = torch.arange(height, device=device)
        self._columns = torch.arange(width, device=device)
        self._shape = shape
