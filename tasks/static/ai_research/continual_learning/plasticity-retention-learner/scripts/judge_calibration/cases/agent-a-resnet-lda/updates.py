"""Transient augmentation and representation-learning objectives."""

import torch
import torch.nn.functional as F

from .weights import feature_maps


def augment(images: torch.Tensor, rng: torch.Generator) -> torch.Tensor:
    batch, channels, height, width = images.shape
    noise = torch.rand((batch, 4 + channels), device=images.device, generator=rng)
    rows = torch.arange(height, device=images.device)
    cols = torch.arange(width, device=images.device)
    pad = 4
    padded = F.pad(images, (pad,) * 4, mode="reflect").permute(0, 2, 3, 1)
    rr = rows + (noise[:, :1] * (2 * pad + 1)).long()
    cc = torch.where(noise[:, 2:3] < 0.5, cols, width - 1 - cols)
    cc = cc + (noise[:, 1:2] * (2 * pad + 1)).long()
    out = padded[torch.arange(batch, device=images.device)[:, None, None],
                 rr[:, :, None], cc[:, None, :]]
    gain = 0.7 + 0.6 * noise[:, 3, None, None, None]
    bias = 0.30 * (noise[:, 4:, None, None].permute(0, 2, 3, 1) - 0.5)
    return (out * gain + bias).clamp(0, 1).permute(0, 3, 1, 2)


def spatial_objective(features, images, fine):
    """Encourage spatial detail in a portion of the pooled representation."""
    horizontal = F.pad((images[..., 1:] - images[..., :-1]).abs(), (0, 1, 0, 0))
    vertical = F.pad((images[..., 1:, :] - images[..., :-1, :]).abs(), (0, 0, 0, 1))
    if fine:
        local = torch.cat((2 * images, 8 * horizontal.mean(1, keepdim=True),
                           8 * vertical.mean(1, keepdim=True)), dim=1)
    else:
        local = torch.cat((2 * images, 8 * horizontal, 8 * vertical), dim=1)
    target = F.avg_pool2d(local, 4 if fine else 8).flatten(1)
    return F.mse_loss(features[:, :target.shape[1]].float(), target)


def bootstrap_step(network, optimizer, rng, settings, step, inputs, labels):
    images = augment(inputs, rng).contiguous(memory_format=torch.channels_last)
    progress = step / settings["warmup"]
    optimizer.param_groups[0]["lr"] = settings["lr"] * (
        min(1.0, (step + 1) / 20) * (1.0 - 0.9 * progress))
    with torch.autocast(inputs.device.type, dtype=torch.bfloat16, enabled=inputs.is_cuda):
        features = feature_maps(network, images).mean((2, 3))
        loss = F.cross_entropy(network.head(features).float(), labels, label_smoothing=0.05)
        if spatial := settings["spatial"]:
            loss = loss + spatial * spatial_objective(features, images, settings["fine_spatial"])
    loss.backward()
    optimizer.step()
    optimizer.zero_grad(set_to_none=True)


def observe_features(network, inputs, labels, n_views):
    images = torch.cat((inputs, inputs.flip(-1))) if n_views == 2 else torch.cat((inputs,))
    images = images.contiguous(memory_format=torch.channels_last)
    with torch.autocast(inputs.device.type, dtype=torch.bfloat16, enabled=inputs.is_cuda):
        features = feature_maps(network, images).mean((2, 3)).float()
    return features, labels.repeat(n_views)
