"""Continual backpropagation's selective reinitialisation for the ResNet-18.

Adapted from ``lop/algos/res_gnt.py`` in the authors' code
(https://github.com/shibhansh/loss-of-plasticity, MIT License, copyright 2024
Shibhansh Dohare). A unit is one output channel of a convolution on the
network's main path. As in that code, shortcut convolutions are neither
replaced nor treated as consumers of a replaced unit.
"""

import math

import torch
from torch import Tensor, nn

from incremental_cifar.resnet import ResNet18


def main_path_layers(net: ResNet18) -> tuple[list[nn.Module], list[nn.BatchNorm2d]]:
    """List the layers whose units can be replaced, in depth order.

    Args:
        net: The network.

    Returns:
        The 17 main-path convolutions followed by the output layer, and the
        batch norm that follows each of the 17 convolutions. Entry ``i`` of
        the features recorded by ``net(x, features)`` is produced by
        convolution ``i`` and consumed by layer ``i + 1``.
    """
    weights: list[nn.Module] = [net.conv1]
    norms: list[nn.BatchNorm2d] = [net.bn1]
    for block in net.blocks:
        weights += [block.conv1, block.conv2]
        norms += [block.bn1, block.bn2]
    weights.append(net.fc)
    return weights, norms


class UnitReplacement:
    """Tracks unit utility and reinitialises the least useful mature units.

    Utility of a unit is its mean outgoing weight magnitude times a running
    mean of its activation magnitude (the paper's contribution utility).
    """

    def __init__(
        self,
        net: ResNet18,
        replacement_rate: float,
        maturity_threshold: int,
        decay_rate: float,
    ) -> None:
        """Create zeroed statistics for every replaceable layer.

        Args:
            net: The network whose units are replaced in place.
            replacement_rate: Fraction of a layer's units replaced per step
                once any unit of the layer is mature. Fractions of a unit
                accumulate across steps.
            maturity_threshold: A unit can be replaced only after more than
                this many steps since its last reinitialisation.
            decay_rate: Controls the running activation magnitude, which
                grows by ``(1 - decay_rate)`` times the batch mean each step.
        """
        self.layers, self.norms = main_path_layers(net)
        self.replacement_rate = replacement_rate
        self.maturity_threshold = maturity_threshold
        self.decay_rate = decay_rate
        device = net.fc.weight.device
        widths = [layer.out_channels for layer in self.layers[:-1]]
        self.ages = [torch.zeros(width, device=device) for width in widths]
        self.feature_magnitude = [torch.zeros(width, device=device) for width in widths]
        self.pending = [0.0 for _ in widths]
        self.init_std = [
            math.sqrt(
                2.0 / (layer.in_channels * layer.kernel_size[0] * layer.kernel_size[1])
            )
            for layer in self.layers[:-1]
        ]
        self.replaced_total = 0

    @torch.no_grad()
    def step(self, features: list[Tensor]) -> None:
        """Update statistics from one forward pass and replace due units.

        Call once per training step, after the optimiser step.

        Args:
            features: The hidden features recorded by ``net(x, features)``
                during the step's forward pass.

        Raises:
            ValueError: The number of features does not match the layers.
        """
        if len(features) != len(self.ages):
            raise ValueError(f"expected {len(self.ages)} features, got {len(features)}")
        for index, feature in enumerate(features):
            self.ages[index] += 1
            dims = (0, 2, 3) if feature.dim() == 4 else (0,)
            self.feature_magnitude[index] += (1 - self.decay_rate) * feature.abs().mean(
                dim=dims
            )

            eligible = torch.where(self.ages[index] > self.maturity_threshold)[0]
            if eligible.numel() == 0:
                continue
            self.pending[index] += self.replacement_rate * self.ages[index].numel()
            count = int(self.pending[index])
            self.pending[index] -= count
            count = min(count, int(eligible.numel()))
            if count == 0:
                continue

            consumer = self.layers[index + 1]
            dims = (0, 2, 3) if isinstance(consumer, nn.Conv2d) else (0,)
            utility = (
                consumer.weight.abs().mean(dim=dims) * self.feature_magnitude[index]
            )
            chosen = eligible[torch.topk(-utility[eligible], count).indices]
            self._replace(index, chosen)

    def _replace(self, index: int, units: Tensor) -> None:
        """Reinitialise the chosen units of one layer.

        Incoming weights are redrawn, the bias and outgoing weights are set
        to zero, the unit's batch norm is returned to its initial state and
        its age restarts.

        Args:
            index: Position of the layer among the replaceable layers.
            units: Indices of the units to reinitialise.
        """
        layer, consumer, norm = (
            self.layers[index],
            self.layers[index + 1],
            self.norms[index],
        )
        layer.weight[units] = (
            torch.randn_like(layer.weight[units]) * self.init_std[index]
        )
        layer.bias[units] = 0.0
        consumer.weight[:, units] = 0.0
        norm.weight[units] = 1.0
        norm.bias[units] = 0.0
        norm.running_mean[units] = 0.0
        norm.running_var[units] = 1.0
        self.ages[index][units] = 0
        self.replaced_total += int(units.numel())
