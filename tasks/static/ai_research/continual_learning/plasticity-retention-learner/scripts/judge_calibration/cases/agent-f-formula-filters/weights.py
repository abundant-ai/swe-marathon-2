"""Weight operations and per-batch augmentation."""

import torch
from torch.nn import functional as F


@torch.no_grad()
def reproject(weight, anchor, present, has_offset=False, previous=None, radius=0.0,
              offset_radius=0.0):
    """Keep the angular optimizer well-scaled and retain its last supervised rows."""
    directions = weight[:, :-1] if has_offset else weight
    unit = F.normalize(directions, dim=1)
    if radius and previous is not None:
        base = F.normalize(anchor[:, :-1] if has_offset else anchor, dim=1)
        delta = unit - base
        factor = (radius / delta.norm(dim=1, keepdim=True).clamp_min(1e-6)).clamp_max(1.0)
        projected = F.normalize(base + factor * delta, dim=1)
        unit = torch.where(previous[:, None], projected, unit)
    directions.copy_(0.55 * unit)
    if has_offset and offset_radius and previous is not None:
        intercept = weight[:, -1]
        bounded = anchor[:, -1] + (intercept - anchor[:, -1]).clamp(-offset_radius, offset_radius)
        intercept.copy_(torch.where(previous, bounded, intercept))
    anchor.copy_(torch.where(present[:, None], weight, anchor))


def augment(images, generator):
    """Mirror and translate each image independently using reflection padding."""
    batch, _, height, width = images.shape
    offsets = torch.randint(-3, 4, (batch, 2), device=images.device, generator=generator)
    flip = torch.rand(batch, device=images.device, generator=generator) < 0.5
    rows = torch.arange(height, device=images.device)[None, :] + offsets[:, :1]
    cols = torch.arange(width, device=images.device)[None, :] + offsets[:, 1:]
    cols = torch.where(flip[:, None], width - 1 - cols, cols)
    rows = torch.minimum(rows.abs(), 2 * height - 2 - rows.abs()).clamp_min(0)
    cols = torch.minimum(cols.abs(), 2 * width - 2 - cols.abs()).clamp_min(0)
    images = images.permute(0, 2, 3, 1)
    return images[torch.arange(batch, device=images.device)[:, None, None],
                  rows[:, :, None], cols[:, None, :]].permute(0, 3, 1, 2)
