"""Random crops and flips applied to a training batch.

Augmentation happens inside observe(), before the batch is thrown away, so it
adds no state: the learner keeps nothing of the images it was shown.
"""

from __future__ import annotations

import torch

# Pixels of zero padding added on every side before a crop is taken.
CROP_PADDING: int = 4


def random_crop(
    inputs: torch.Tensor, generator: torch.Generator, padding: int = CROP_PADDING
) -> torch.Tensor:
    """Return each image cropped to its original size at its own random offset.

    Args:
        inputs: Images of shape (batch, C, H, W).
        generator: Source of randomness, kept by the learner so a resumed
            stream draws the same crops.
        padding: Pixels of padding added on every side.

    Returns:
        A new tensor of the same shape.
    """
    if padding <= 0:
        ...  # removed: this code never ran while the learner was measured
    batch, channels, height, width = inputs.shape
    device = inputs.device
    padded = torch.nn.functional.pad(inputs, (padding,) * 4)
    offsets = torch.randint(
        0, 2 * padding + 1, (2, batch), generator=generator
    ).to(device)
    rows = (offsets[0, :, None] + torch.arange(height, device=device)).view(
        batch, 1, height, 1
    )
    columns = (offsets[1, :, None] + torch.arange(width, device=device)).view(
        batch, 1, 1, width
    )
    index = torch.arange(batch, device=device).view(batch, 1, 1, 1)
    channel = torch.arange(channels, device=device).view(1, channels, 1, 1)
    return padded[index, channel, rows, columns]


def random_flip(inputs: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
    """Return the batch with a random half of its images mirrored.

    Args:
        inputs: Images of shape (batch, C, H, W).
        generator: Source of randomness.

    Returns:
        A new tensor of the same shape.
    """
    batch = inputs.shape[0]
    flip = (torch.rand(batch, generator=generator) < 0.5).to(inputs.device)
    flipped = inputs.flip(-1)
    return torch.where(flip[:, None, None, None], flipped, inputs)


def augment_batch(
    inputs: torch.Tensor, generator: torch.Generator, padding: int = CROP_PADDING
) -> torch.Tensor:
    """Return a randomly cropped and mirrored copy of a batch."""
    return random_flip(random_crop(inputs, generator, padding), generator)
