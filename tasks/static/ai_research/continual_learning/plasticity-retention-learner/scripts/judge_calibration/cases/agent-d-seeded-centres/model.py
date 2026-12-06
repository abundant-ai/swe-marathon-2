"""The network the learner carries: a feature trunk and one row per class.

The trunk turns an image into a feature vector. The classifier is one weight
row and one bias per class, kept beside the trunk rather than inside it, so
the update rule can move the rows of the classes in the current batch and
leave every other row untouched.
"""

from __future__ import annotations

import torch
from torch import nn

from plasticity_retention_learner.networks import build_trunk, unit_normalise


class LearnerNetwork(nn.Module):
    """One or more trunks, concatenated, plus a classifier row for each class.

    Several trunks of the same shape started from different seeds see the same
    images but make different mistakes, so the concatenation of their features
    separates classes that either one alone confuses. They are trained and then
    held still together.
    """

    def __init__(
        self,
        input_shape: tuple[int, int, int],
        n_classes: int,
        arch: str,
        width: int,
        device: str,
        unit: bool = False,
        trunk_count: int = 1,
    ) -> None:
        """Create the trunk and the classifier rows.

        Args:
            input_shape: Channels, height, and width of one image.
            n_classes: Number of classifier rows.
            arch: Trunk architecture name.
            width: Base channel width of the trunk.
            device: Device the network lives on.
            unit: Whether to scale every feature vector to unit length.
            trunk_count: How many independently initialised trunks to stack.
        """
        super().__init__()
        self.unit = unit
        self.trunks = nn.ModuleList(
            build_trunk(arch, input_shape, width) for _ in range(max(1, trunk_count))
        )
        self.feature_dim = sum(trunk.feature_dim for trunk in self.trunks)
        self.weight = nn.Parameter(torch.zeros(n_classes, self.feature_dim))
        self.bias = nn.Parameter(torch.zeros(n_classes))
        self.to(device)

    def features(self, inputs: torch.Tensor) -> torch.Tensor:
        """Return one feature vector per image, one block per trunk."""
        features = torch.cat([trunk(inputs) for trunk in self.trunks], dim=1)
        return unit_normalise(features) if self.unit else features

    def row_scores(self, features: torch.Tensor, rows: torch.Tensor) -> torch.Tensor:
        """Return the raw score of the chosen class rows.

        Args:
            features: Feature vectors, shape (batch, feature_dim).
            rows: Class indices wanted, shape (k,).

        Returns:
            Scores of shape (batch, k).
        """
        return features @ self.weight[rows].t() + self.bias[rows]
