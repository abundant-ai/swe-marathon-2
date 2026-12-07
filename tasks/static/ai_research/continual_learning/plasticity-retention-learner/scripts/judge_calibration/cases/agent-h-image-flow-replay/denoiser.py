"""Online generative replay with a shared class-conditional velocity network."""

import math

import torch
from torch import nn
from torch.nn import functional as F


class ModulatedBlock(nn.Module):
    def __init__(self, width, condition_width):
        super().__init__()
        self.norm1 = nn.GroupNorm(8, width)
        self.conv1 = nn.Conv2d(width, width, 3, padding=1)
        self.norm2 = nn.GroupNorm(8, width)
        self.condition = nn.Linear(condition_width, 2 * width)
        self.conv2 = nn.Conv2d(width, width, 3, padding=1)

    def forward(self, hidden, condition):
        residual = self.conv1(F.silu(self.norm1(hidden)))
        scale, bias = self.condition(F.silu(condition)).chunk(2, dim=1)
        residual = self.norm2(residual) * (1 + scale[:, :, None, None]) + bias[:, :, None, None]
        return hidden + self.conv2(F.silu(residual))


class Denoiser(nn.Module):
    def __init__(self, channels, labels, width):
        super().__init__()
        condition_width = 2 * width
        self.label = nn.Embedding(labels, condition_width)
        self.time = nn.Sequential(nn.Linear(16, condition_width), nn.SiLU(),
                                  nn.Linear(condition_width, condition_width))
        self.stem = nn.Conv2d(channels, width, 3, padding=1)
        self.front = ModulatedBlock(width, condition_width)
        self.down = nn.Conv2d(width, 2 * width, 3, stride=2, padding=1)
        self.middle = nn.ModuleList(ModulatedBlock(2 * width, condition_width) for _ in range(3))
        self.up = nn.Conv2d(2 * width, 4 * width, 1)
        self.back = ModulatedBlock(width, condition_width)
        self.out = nn.Sequential(nn.GroupNorm(8, width), nn.SiLU(),
                                 nn.Conv2d(width, channels, 3, padding=1))

    def forward(self, inputs, time, labels):
        frequency = 2.0 ** torch.arange(8, device=inputs.device, dtype=torch.float32)
        phase = time[:, None] * frequency[None, :] * math.pi
        condition = self.time(torch.cat((phase.sin(), phase.cos()), dim=1)) + self.label(labels)
        skip = self.front(self.stem(inputs), condition)
        hidden = self.down(skip)
        for block in self.middle:
            hidden = block(hidden, condition)
        hidden = F.pixel_shuffle(self.up(hidden), 2)[:, :, :skip.shape[2], :skip.shape[3]]
        return self.out(self.back(skip + hidden, condition)).float()


def normal(shape, device, generator):
    return torch.randn(shape, device=device, generator=generator).contiguous(memory_format=torch.channels_last)


@torch.no_grad()
def sample(network, labels, shape, generator, steps, heun):
    current = normal(shape, labels.device, generator)
    for step in range(steps):
        time = current.new_full((current.shape[0],), 1 - step / steps)
        velocity = network(current, time, labels)
        proposal = current - (1 / steps) * velocity
        if heun and step + 1 < steps:
            following = network(proposal, time - 1 / steps, labels)
            proposal = current - (1 / steps) * ((velocity + following) * .5)
        current = proposal
    return current.clamp(-1, 1)


def train_objective(network, teacher, real, real_labels, old_labels, replay, generator,
                    distill, background):
    if old_labels is None:
        clean, labels = real, real_labels
    else:
        auxiliary = (1 - background) * replay + background * real[:len(replay)]
        clean, labels = torch.cat((real, auxiliary)), torch.cat((real_labels, old_labels))
    time = torch.rand((len(clean),), generator=generator, device=clean.device)
    sigma = time[:, None, None, None]
    alpha = 1 - sigma
    noise = normal(clean.shape, clean.device, generator)
    noisy = alpha * clean + sigma * noise
    targets = noise - clean
    velocity = network(noisy, time, labels)
    live = F.mse_loss(velocity[:len(real)], targets[:len(real)])
    if old_labels is None:
        return live
    with torch.no_grad():
        old = teacher(noisy[len(real):], time[len(real):], old_labels)
    return live + distill * F.mse_loss(velocity[len(real):], old)
