"""Stochastic image augmentation and first-phase supervised update."""

import torch
from torch.nn import functional as F


def augment(inputs, generator, strength=1.0):
    batch, channels, height, width = inputs.shape
    draws = torch.rand((batch, 7), generator=generator, device=inputs.device)
    angle = (draws[:, 0] - 0.5) * (0.45 * strength)
    scale = 1 + (draws[:, 1] - 0.5) * (0.38 * strength)
    cosine = angle.cos() * scale
    sine = angle.sin() * scale
    flip = torch.where(draws[:, 2] < 0.5, -1., 1.)
    translate = (draws[:, 3:5] - 0.5) * (0.45 * strength)
    theta = torch.stack((cosine * flip, -sine, translate[:, 0],
                         sine * flip, cosine, translate[:, 1]), dim=1).reshape(-1, 2, 3)
    grid = F.affine_grid(theta, (batch, channels, height, width), align_corners=False)
    images = F.grid_sample(inputs, grid, padding_mode="reflection", align_corners=False)
    contrast = 1 + (draws[:, 5, None, None, None] - 0.5) * (0.45 * strength)
    brightness = (draws[:, 6, None, None, None] - 0.5) * (0.27 * strength)
    return ((images - 0.5) * contrast + 0.5 + brightness).contiguous(
        memory_format=torch.channels_last
    )


def augment_twice(inputs, generator):
    return torch.cat((augment(inputs, generator, 1.25), augment(inputs, generator, 1.25)))


def optimizer_for(network):
    return torch.optim.AdamW(network.parameters(), lr=0.0013, weight_decay=0.035,
                             fused=next(network.parameters()).is_cuda)


def supervised_step(network, optimizer, images, labels, known, examples):
    rate = 0.0013 * min(1., (examples + 128) / 1024) / (1 + examples / 70000) ** 0.72
    optimizer.param_groups[0]["lr"] = rate
    with torch.enable_grad(), torch.autocast(images.device.type, dtype=torch.bfloat16,
                                            enabled=images.is_cuda):
        logits = network(images).float().masked_fill(~known, -1e4)
        selected = logits.gather(1, labels[:, None]).squeeze(1)
        smooth = logits.masked_fill(~known, 0).sum(dim=1) / known.sum().clamp_min(1)
        loss = (logits.logsumexp(dim=1) - 0.95 * selected - 0.05 * smooth).mean()
        loss.backward()
    optimizer.step()
    optimizer.zero_grad(set_to_none=True)


def contrastive_step(network, optimizer, images, labels, known, examples):
    """Joint class prediction and recognition of the other view of each image."""
    rate = 0.0013 * min(1., (examples + 128) / 1024) / (1 + examples / 70000) ** 0.64
    optimizer.param_groups[0]['lr'] = rate
    with torch.enable_grad(), torch.autocast(images.device.type, dtype=torch.bfloat16,
                                            enabled=images.is_cuda):
        logits, projection = network(images, projection=True)
        logits = logits.float().masked_fill(~known, -1e4)
        supervised = F.cross_entropy(logits, labels.repeat(2))
        vectors = F.normalize(projection.float(), dim=1)
        similarity = (vectors @ vectors.T).float() / 0.14
        diagonal = torch.eye(len(images), device=images.device, dtype=torch.bool)
        similarities = similarity.masked_fill(diagonal, -1e4)
        indices = torch.arange(len(images), device=images.device)
        targets = (indices + len(labels)) % len(images)
        loss = supervised + 0.65 * F.cross_entropy(similarities, targets)
        loss.backward()
    optimizer.step()
    optimizer.zero_grad(set_to_none=True)
