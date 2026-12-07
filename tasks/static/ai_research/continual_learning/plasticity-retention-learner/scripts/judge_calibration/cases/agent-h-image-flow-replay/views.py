"""A rendered current view narrows the gap between real and replay training."""

import torch

from .denoiser import normal


@torch.no_grad()
def rendered_view(learner, coarse, images, labels, fraction):
    settings = learner.settings
    generator, device = learner.generator, learner.device
    times = .22 + (settings["bridge_noise"] - .22) * torch.rand((len(coarse),), generator=generator, device=device)
    sigma = times[:, None, None, None]
    noise = normal(coarse.shape, device, generator)
    noisy = (1 - sigma) * coarse + sigma * noise
    smoother = getattr(learner, "ema_denoiser", learner.denoiser)
    velocity = smoother(noisy, times, labels)
    proposal = ((noisy - sigma * velocity + 1) * .5).clamp(0, 1)
    draws = torch.rand((len(images), 1, 1, 1), generator=generator, device=device)
    strength = settings["bridge_strength"] * (draws < fraction).float()
    strength = strength * min(1., (learner.step + 1) / 100.)
    return torch.lerp(images, proposal, strength)
