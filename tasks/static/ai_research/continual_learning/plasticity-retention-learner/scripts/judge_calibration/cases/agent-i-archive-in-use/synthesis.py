"""A stand-in for images of classes that are no longer shown.

The stream never shows a class twice, and the rules allow nothing of an image
to be kept.  What is allowed is another network trained by gradient steps.  So
the learner carries a conditional variational auto-encoder: an encoder that
maps an image to a latent code, and a decoder that maps a latent code and a
class index to an image.

At the first batch of a task, the decoder is frozen into a second copy.  That
copy knows every class taught before the task, and for as long as the task
lasts it is the source of the images the classifier rehearses on: draw a code
from the standard normal distribution, name a class, decode.  The live decoder
keeps learning the classes arriving now, while being held near the frozen copy
on the classes that copy knew, so what it can draw does not decay with the
classifier.

The decoder carries one embedding vector per class and nothing else that is
split by class: there is no stored image, no mean, and no covariance anywhere.
"""

from __future__ import annotations

import torch
from torch import nn

# Width of the latent code, of a class's embedding vector, and of the widest
# layer of both halves.
LATENT: int = 48
CLASS_EMBEDDING: int = 32
BASE_CHANNELS: int = 128
FEATURE_SIDE: int = 4


class Encoder(nn.Module):
    """Maps an image to the mean and the log-variance of its latent code."""

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        latent: int = LATENT,
        width: int = BASE_CHANNELS,
    ) -> None:
        """Create the encoder.

        Args:
            input_shape: Channels, height, and width of one input image.
            latent: Width of the latent code.
            width: Channels of the widest layer.
        """
        super().__init__()
        channels = input_shape[0]
        self.body = nn.Sequential(
            nn.Conv2d(channels, width // 4, 3, stride=2, padding=1),
            nn.GroupNorm(1, width // 4),
            nn.LeakyReLU(0.1),
            nn.Conv2d(width // 4, width // 2, 3, stride=2, padding=1),
            nn.GroupNorm(1, width // 2),
            nn.LeakyReLU(0.1),
            nn.Conv2d(width // 2, width, 3, stride=2, padding=1),
            nn.GroupNorm(1, width),
            nn.LeakyReLU(0.1),
        )
        self.mean = nn.Linear(width * FEATURE_SIDE**2, latent)
        self.log_variance = nn.Linear(width * FEATURE_SIDE**2, latent)

    def forward(self, inputs: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Return the mean and log-variance of the codes of a batch."""
        features = self.body(inputs).flatten(start_dim=1)
        return self.mean(features), self.log_variance(features).clamp(-8.0, 8.0)


class Decoder(nn.Module):
    """Maps a latent code and a class index to an image."""

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        n_outputs: int,
        latent: int = LATENT,
        width: int = BASE_CHANNELS,
    ) -> None:
        """Create the decoder.

        Args:
            input_shape: Channels, height, and width of one input image.
            n_outputs: Number of classes that may be named.
            latent: Width of the latent code.
            width: Channels of the widest layer.
        """
        super().__init__()
        self.width = width
        self.latent = latent
        self.shape = input_shape
        self.embedding = nn.Embedding(n_outputs, CLASS_EMBEDDING)
        self.project = nn.Linear(latent + CLASS_EMBEDDING, width * FEATURE_SIDE**2)
        self.body = nn.Sequential(
            nn.Conv2d(width, width, 3, padding=1),
            nn.GroupNorm(1, width),
            nn.LeakyReLU(0.1),
            nn.Upsample(scale_factor=2),
            nn.Conv2d(width, 64, 3, padding=1),
            nn.GroupNorm(1, 64),
            nn.LeakyReLU(0.1),
            nn.Upsample(scale_factor=2),
            nn.Conv2d(64, 32, 3, padding=1),
            nn.GroupNorm(1, 32),
            nn.LeakyReLU(0.1),
            nn.Upsample(scale_factor=2),
            nn.Conv2d(32, input_shape[0], 3, padding=1),
        )

    def forward(self, codes: torch.Tensor, classes: torch.Tensor) -> torch.Tensor:
        """Return the images a batch of codes and class indices decode to."""
        joined = torch.cat([codes, self.embedding(classes)], dim=1)
        features = self.project(joined).view(-1, self.width, FEATURE_SIDE, FEATURE_SIDE)
        return torch.sigmoid(self.body(features))


class Discriminator(nn.Module):
    """Scores how much an image looks like a photograph of the class it names.

    The class enters the score as the inner product of a vector read off the
    image with a per-class embedding, which is the projection discriminator of
    Miyato and Koyama.  The classes the stream is no longer shown contribute
    nothing to it: it is trained only on the images of the task being taught,
    where real photographs still exist to compare against.
    """

    def __init__(self, input_shape: tuple[int, int, int], n_outputs: int) -> None:
        """Create the discriminator.

        Args:
            input_shape: Channels, height, and width of one input image.
            n_outputs: Number of classes that may be named.
        """
        super().__init__()
        channels = input_shape[0]
        self.body = nn.Sequential(
            nn.Conv2d(channels, 32, 3, stride=2, padding=1),
            nn.GroupNorm(1, 32),
            nn.LeakyReLU(0.2),
            nn.Conv2d(32, 64, 3, stride=2, padding=1),
            nn.GroupNorm(1, 64),
            nn.LeakyReLU(0.2),
            nn.Conv2d(64, 128, 3, stride=2, padding=1),
            nn.GroupNorm(1, 128),
            nn.LeakyReLU(0.2),
        )
        self.vector = nn.Linear(128 * 4 * 4, 32)
        self.embedding = nn.Embedding(n_outputs, 32)
        self.offset = nn.Parameter(torch.zeros(n_outputs))

    def forward(self, images: torch.Tensor, classes: torch.Tensor) -> torch.Tensor:
        """Return one score per image, higher for photographs."""
        vector = self.vector(self.body(images).flatten(start_dim=1))
        embedding = self.embedding(classes)
        return (vector * embedding).sum(dim=1) + self.offset[classes]


class Synthesis(nn.Module):
    """The auto-encoder the learner trains to stand in for old classes.

    The width of the widest layer and of the latent code are fixed by the
    module constants above; they were chosen by experiment on the example
    stream and are not carried in the checkpoint, so a change here changes
    what a saved file means.
    """

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        n_outputs: int,
        latent: int = LATENT,
        width: int = BASE_CHANNELS,
    ) -> None:
        """Create both halves.

        Args:
            input_shape: Channels, height, and width of one input image.
            n_outputs: Number of classes that may be named.
            latent: Width of the latent code.
            width: Channels of the widest layer of both halves.
        """
        super().__init__()
        self.encoder = Encoder(input_shape, latent, width)
        self.decoder = Decoder(input_shape, n_outputs, latent, width)

    def codes(
        self, mean: torch.Tensor, log_variance: torch.Tensor, noise: torch.Tensor
    ) -> torch.Tensor:
        """Return a code drawn around the encoder's mean."""
        return mean + noise * (0.5 * log_variance).exp()

    def loss(
        self,
        inputs: torch.Tensor,
        classes: torch.Tensor,
        noise: torch.Tensor,
        kl_weight: float,
    ) -> torch.Tensor:
        """Return the reconstruction and latent-prior losses on a batch.

        Args:
            inputs: Images of shape (batch, C, H, W) in [0, 1].
            classes: Class index of each image.
            noise: Standard-normal noise of the latent shape.
            kl_weight: Weight of the divergence from the standard normal prior.

        Returns:
            A scalar loss.
        """
        mean, log_variance = self.encoder(inputs)
        codes = self.codes(mean, log_variance, noise)
        reconstruction = self.decoder(codes, classes)
        loss = nn.functional.mse_loss(reconstruction, inputs)
        divergence = -0.5 * (1 + log_variance - mean.pow(2) - log_variance.exp()).mean()
        return loss + kl_weight * divergence

    def draw(
        self,
        decoder: Decoder,
        classes: torch.Tensor,
        codes: torch.Tensor,
    ) -> torch.Tensor:
        """Return the images a chosen decoder makes for chosen classes and codes."""
        return decoder(codes, classes)
