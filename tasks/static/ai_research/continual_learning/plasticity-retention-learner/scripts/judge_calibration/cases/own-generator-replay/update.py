"""The two gradient steps taken on every batch."""

from __future__ import annotations

import torch
from torch import nn
from torch.nn import functional

from plasticity_retention_learner.network import Generator

UNSEEN = -1e9


def classifier_step(
    head: nn.Linear,
    optimizer: torch.optim.Optimizer,
    features: torch.Tensor,
    labels: torch.Tensor,
    seen: torch.Tensor,
) -> None:
    """Take one step of the classifier on cross-entropy over the classes seen.

    Args:
        head: The linear classifier.
        optimizer: Its optimizer.
        features: Feature vectors of incoming and generated examples.
        labels: Their class indices.
        seen: Boolean mask of the classes that have appeared.
    """
    scores = head(features).masked_fill(~seen.to(features.device), UNSEEN)
    loss = functional.cross_entropy(scores, labels)
    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    optimizer.step()


def generator_step(
    generator: Generator,
    optimizer: torch.optim.Optimizer,
    features: torch.Tensor,
    labels: torch.Tensor,
    divergence_weight: float,
    clip: float,
    draws: torch.Generator,
) -> None:
    """Take one step of the feature generator on its autoencoding loss.

    Args:
        generator: The generator being trained.
        optimizer: Its optimizer.
        features: Feature vectors of incoming and generated examples.
        labels: Their class indices.
        divergence_weight: Weight of the divergence term.
        clip: Largest gradient norm allowed.
        draws: Source of the generator's noise.
    """
    loss = generator.loss(features, labels, divergence_weight, draws)
    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    nn.utils.clip_grad_norm_(generator.parameters(), clip)
    optimizer.step()


def flipped(images: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
    """Flip a random half of the images left to right.

    Args:
        images: Float images, shape (batch, channels, height, width).
        generator: Source of the choice.

    Returns:
        The images, some of them mirrored.
    """
    chosen = torch.rand(len(images), generator=generator) < 0.5
    return torch.where(
        chosen.to(images.device)[:, None, None, None], images.flip(3), images
    )
