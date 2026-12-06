"""Current-batch-only geometric augmentation with an explicit RNG."""

import torch
from torch.nn import functional as F


def reflected_crop(inputs, generator, radius=3):
    batch, _, height, width = inputs.shape
    border = min(radius, height - 1, width - 1)
    shifts = torch.randint(-border, border + 1, (2, batch, 1, 1),
                           device=inputs.device, generator=generator)
    flip = torch.rand((batch, 1, 1), device=inputs.device, generator=generator) < 0.5
    rows = torch.arange(height, device=inputs.device)[None, :, None]
    columns = torch.arange(width, device=inputs.device)[None, None, :]
    columns = torch.where(flip, width - 1 - columns, columns)
    padded = F.pad(inputs, (border,) * 4, mode="reflect").permute(0, 2, 3, 1)
    index = torch.arange(batch, device=inputs.device)[:, None, None]
    return padded[index, rows + shifts[0] + border,
                  columns + shifts[1] + border].permute(0, 3, 1, 2)
