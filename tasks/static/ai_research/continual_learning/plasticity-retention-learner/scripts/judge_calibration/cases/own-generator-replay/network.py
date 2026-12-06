"""The three networks: a fixed encoder, a linear classifier, and a feature generator."""

from __future__ import annotations

import torch
from torch import nn
from torch.nn import functional

TAG_WIDTH = 32


class Encoder(nn.Module):
    """Two convolutions whose pooled activations form the feature vector.

    The weights stay at their random initial values, so the features of an
    image never change during a stream.
    """

    def __init__(self, channels: int, width: int) -> None:
        """Create the convolutions.

        Args:
            channels: Channels of the input images.
            width: Channels of the first convolution; the second has twice
                as many.
        """
        super().__init__()
        self.first = nn.Conv2d(channels, width, 5, padding=2)
        self.second = nn.Conv2d(width, 2 * width, 3, padding=1)
        self.features = 12 * width
        self.requires_grad_(False)

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        """Return one normalised feature vector per image.

        Args:
            images: Float images, shape (batch, channels, height, width).

        Returns:
            Features of shape (batch, self.features), each row normalised to
            zero mean and unit variance by itself.
        """
        near = functional.silu(self.first(images))
        far = functional.silu(self.second(functional.avg_pool2d(near, 2)))
        pooled = [
            functional.adaptive_avg_pool2d(maps, 2).flatten(1) for maps in (near, far)
        ]
        joined = torch.cat(pooled, dim=1)
        return functional.layer_norm(joined, joined.shape[1:])


class Generator(nn.Module):
    """A conditional variational autoencoder over feature vectors.

    One set of weights serves every class; a class enters through its
    embedding vector only.
    """

    def __init__(self, features: int, classes: int, latent: int, hidden: int) -> None:
        """Create the recognition and generation halves.

        Args:
            features: Length of a feature vector.
            classes: Number of classes that can be named.
            latent: Length of the latent code.
            hidden: Width of the hidden layers.
        """
        super().__init__()
        self.latent = latent
        self.tag = nn.Embedding(classes, TAG_WIDTH)
        self.recognise = nn.Sequential(
            nn.Linear(features + TAG_WIDTH, hidden),
            nn.SiLU(),
            nn.Linear(hidden, 2 * latent),
        )
        self.generate = nn.Sequential(
            nn.Linear(latent + TAG_WIDTH, hidden),
            nn.SiLU(),
            nn.Linear(hidden, hidden),
            nn.SiLU(),
            nn.Linear(hidden, features),
        )

    def loss(
        self,
        features: torch.Tensor,
        labels: torch.Tensor,
        divergence_weight: float,
        generator: torch.Generator,
    ) -> torch.Tensor:
        """Return the reconstruction error plus the weighted divergence.

        Args:
            features: Feature vectors, shape (batch, features).
            labels: Class index of every vector.
            divergence_weight: Weight of the divergence of the code from a
                standard normal.
            generator: Source of the noise added to the code.

        Returns:
            A scalar loss.
        """
        tags = self.tag(labels)
        mean, log_variance = self.recognise(torch.cat([features, tags], dim=1)).chunk(
            2, dim=1
        )
        noise = torch.randn(mean.shape, generator=generator).to(mean.device)
        code = mean + noise * (0.5 * log_variance).exp()
        rebuilt = self.generate(torch.cat([code, tags], dim=1))
        error = functional.mse_loss(rebuilt, features, reduction="none").sum(1).mean()
        divergence = -0.5 * (1 + log_variance - mean**2 - log_variance.exp()).sum(1)
        return error + divergence_weight * divergence.mean()

    def sample(self, labels: torch.Tensor, generator: torch.Generator) -> torch.Tensor:
        """Draw one feature vector for each named class.

        Args:
            labels: Class indices, shape (count,).
            generator: Source of the latent codes.

        Returns:
            Feature vectors of shape (count, features).
        """
        code = torch.randn(len(labels), self.latent, generator=generator).to(
            labels.device
        )
        return self.generate(torch.cat([code, self.tag(labels)], dim=1))
