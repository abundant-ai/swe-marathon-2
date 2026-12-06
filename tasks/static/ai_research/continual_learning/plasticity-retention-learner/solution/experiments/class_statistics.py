"""Class statistics of features, used only by the streaming LDA comparison.

Only sums over many examples are kept: per-class counts and feature sums,
and one scatter matrix shared by all classes. No example or per-example
feature is stored.
"""

from __future__ import annotations

import torch


class ClassStatistics:
    """Per-class means and a shared within-class covariance of features."""

    def __init__(self, n_classes: int, size: int, device: str) -> None:
        """Start with no observations.

        Args:
            n_classes: Number of output units.
            size: Length of a feature vector.
            device: Device of the accumulators.
        """
        self.counts = torch.zeros(n_classes, dtype=torch.float64, device=device)
        self.sums = torch.zeros((n_classes, size), dtype=torch.float64, device=device)
        self.scatter = torch.zeros((size, size), dtype=torch.float64, device=device)

    def update(self, features: torch.Tensor, labels: torch.Tensor) -> None:
        """Fold a batch into the accumulators.

        Args:
            features: Feature vectors, shape (batch, size).
            labels: Output-unit indices, shape (batch,).
        """
        features = features.detach().double()
        self.counts.index_add_(0, labels, torch.ones_like(labels, dtype=torch.float64))
        self.sums.index_add_(0, labels, features)
        self.scatter.addmm_(features.T, features)

    def ready(self, minimum: int) -> torch.Tensor:
        """Return the indices of classes with at least minimum observations."""
        return torch.nonzero(self.counts >= minimum).flatten()

    def means(self) -> torch.Tensor:
        """Return the mean feature of every class; zeros for unseen classes."""
        return self.sums / self.counts.clamp_min(1.0)[:, None]

    def covariance_factor(self, shrinkage: float) -> torch.Tensor:
        """Return a lower-triangular factor of the shared within-class covariance.

        Args:
            shrinkage: Share of the mean variance added to the diagonal.

        Returns:
            L with L @ L.T equal to the shrunk covariance, float32.
        """
        means = self.means()
        within = self.scatter - (means * self.counts[:, None]).T @ means
        total = self.counts.sum().clamp_min(2.0)
        covariance = within / (total - 1.0)
        covariance = (covariance + covariance.T) / 2
        scale = covariance.diagonal().mean().clamp_min(1e-8)
        eye = torch.eye(len(covariance), dtype=torch.float64, device=covariance.device)
        return torch.linalg.cholesky(covariance + shrinkage * scale * eye).float()

    def state(self) -> dict[str, torch.Tensor]:
        """Return the accumulators."""
        return {"counts": self.counts, "sums": self.sums, "scatter": self.scatter}

    def restore(self, saved: dict[str, torch.Tensor]) -> None:
        """Continue from a state() result."""
        self.counts.copy_(saved["counts"])
        self.sums.copy_(saved["sums"])
        self.scatter.copy_(saved["scatter"])
