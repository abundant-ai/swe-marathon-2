"""Replay/current mixture, augmentation, and prior-corrected classification."""

import torch
import torch.nn.functional as F


def augment(images, generator, strength, keep=0):
    if not strength:
        return images
    count, _, height, width = images.shape
    random = torch.rand((count, 8), device=images.device, generator=generator)
    random = random * 2 - 1
    affine = images.new_zeros((count, 2, 3))
    affine[:, 0, 0] = torch.where(random[:, 0] < 0, -1, 1) * (1 + 0.16 * strength * random[:, 1])
    affine[:, 1, 1] = 1 + 0.16 * strength * random[:, 1]
    affine[:, 0, 2] = 0.20 * strength * random[:, 2]
    affine[:, 1, 2] = 0.20 * strength * random[:, 3]
    affine[:, 1, 0] = 0.12 * strength * random[:, 4]
    affine[:, 0, 1] = -affine[:, 1, 0]
    grid = F.affine_grid(affine, images.shape, align_corners=False)
    transformed = F.grid_sample(images, grid, padding_mode='reflection', align_corners=False)
    transformed = transformed * (1 + random[:, 5, None, None, None] * 0.25 * strength)
    transformed = (transformed + random[:, 6, None, None, None] * 0.12 * strength).clamp_(0, 1)
    return torch.where(random[:, 7, None, None, None] < 2 * keep - 1, images, transformed) if keep else transformed


def train_step(network, optimizer, images, labels, prior, generator, config, current_count, present):
    images = augment(images, generator, config['augment'], config['aug_keep'])
    if config['mixup']:
        shuffle = torch.randperm(len(labels), device=labels.device, generator=generator)
        partner = torch.rand(len(labels), device=labels.device, generator=generator) * config['mixup']
        images = images.lerp(images[shuffle], partner[:, None, None, None])
    images = images.contiguous(memory_format=torch.channels_last)
    optimizer.zero_grad(set_to_none=True)
    with torch.autocast(images.device.type, dtype=torch.bfloat16,
                        enabled=config['amp'] and images.is_cuda):
        logits = network(images)
    adjusted = logits.float() + prior
    if config['mixup']:
        original = F.cross_entropy(adjusted, labels, reduction='none')
        alternate = F.cross_entropy(adjusted, labels[shuffle], reduction='none')
        loss = original.lerp(alternate, partner).mean()
    else:
        loss = F.cross_entropy(adjusted, labels)
    if config['current_aux']:
        local = logits[:current_count].float().masked_fill(~present, -1e4)
        loss = loss + config['current_aux'] * F.cross_entropy(local, labels[:current_count])
    loss.backward()
    optimizer.step()
