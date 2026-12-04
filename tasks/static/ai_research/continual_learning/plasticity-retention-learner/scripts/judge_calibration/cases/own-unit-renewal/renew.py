"""Continual backpropagation: replaces the least useful hidden units.

Follows Dohare et al., "Loss of plasticity in deep continual learning"
(Nature 2024), with the contribution utility and Adam statistics reset.
"""

from __future__ import annotations

import math

import torch
from plasticity_retention_runtime.networks import ACTIVATIONS
from torch import nn


def layers_of(network: nn.Module) -> list[nn.Module]:
    """Return the weight layers of the network in forward order, head last."""
    return [*getattr(network, "convs", []), *network.hidden, network.head]


def forward_with_features(
    network: nn.Module, inputs: torch.Tensor
) -> tuple[torch.Tensor, list[torch.Tensor]]:
    """Run the network and keep the mean absolute output of every hidden unit.

    Args:
        network: An Mlp or Cnn of the runtime.
        inputs: A batch of images.

    Returns:
        The logits, and for each hidden layer a detached vector with one
        value per unit or channel.
    """
    act = ACTIVATIONS[network.activation]
    features = inputs
    seen: list[torch.Tensor] = []
    if hasattr(network, "convs"):
        for conv, norm in zip(network.convs, network.conv_norms, strict=True):
            features = act(norm(conv(features)))
            seen.append(features.detach().abs().mean(dim=(0, 2, 3)))
            features = torch.max_pool2d(features, 2)
    features = features.flatten(start_dim=1)
    for layer, norm in zip(network.hidden, network.hidden_norms, strict=True):
        features = act(norm(layer(features)))
        seen.append(features.detach().abs().mean(dim=0))
    return network.head(features), seen


class Renewal:
    """Tracks unit utilities and reinitialises the least useful mature units."""

    def __init__(
        self, network: nn.Module, rate: float, maturity: int, decay: float, seed: int
    ) -> None:
        """Start with zero utilities and ages.

        Args:
            network: The network being trained.
            rate: Share of mature units of a layer replaced per step.
            maturity: Steps a unit is protected after being replaced.
            decay: Decay of the running utility.
            seed: Seed of the generator that draws new weights.
        """
        self.rate, self.maturity, self.decay = rate, maturity, decay
        layers = layers_of(network)[:-1]
        device = layers[0].weight.device
        self.utility = [torch.zeros(len(m.bias), device=device) for m in layers]
        self.age = [
            torch.zeros(len(m.bias), dtype=torch.long, device=device) for m in layers
        ]
        self.pending = [0.0 for _ in layers]
        self.generator = torch.Generator().manual_seed(seed + 77)

    @torch.no_grad()
    def step(
        self,
        network: nn.Module,
        seen: list[torch.Tensor],
        optimizer: torch.optim.Optimizer,
        initial: list[torch.Tensor] | None,
    ) -> None:
        """Update utilities and replace units where one is due.

        Args:
            network: The network being trained.
            seen: Mean absolute output per hidden unit, from the last forward.
            optimizer: Its Adam optimizer; statistics of replaced weights
                are zeroed.
            initial: The weights the network is pulled toward, in parameter
                order, or None. Replaced units get their new start there too.
        """
        layers = layers_of(network)
        for index, activity in enumerate(seen):
            layer, after = layers[index], layers[index + 1]
            units = len(activity)
            outgoing = after.weight.abs()
            if outgoing.dim() == 4:
                outgoing = outgoing.sum(dim=(0, 2, 3))
            else:
                outgoing = outgoing.view(len(outgoing), units, -1).sum(dim=(0, 2))
            self.utility[index].mul_(self.decay).add_(
                activity * outgoing, alpha=1 - self.decay
            )
            self.age[index] += 1
            mature = self.age[index] > self.maturity
            self.pending[index] += self.rate * int(mature.sum())
            count = int(self.pending[index])
            if count < 1:
                continue
            self.pending[index] -= count
            corrected = self.utility[index] / (
                1 - self.decay ** self.age[index].clamp(min=1).double()
            ).float()
            corrected[~mature] = math.inf
            chosen = torch.topk(-corrected, count).indices
            fresh = torch.empty_like(layer.weight[: len(chosen)]).cpu()
            fan_in = fresh[0].numel()
            bound = 1 / math.sqrt(fan_in)
            fresh.uniform_(-bound, bound, generator=self.generator)
            fresh = fresh.to(layer.weight.device)
            layer.weight[chosen] = fresh
            layer.bias[chosen] = 0.0
            if after.weight.dim() == 4:
                after.weight[:, chosen] = 0.0
                columns = chosen
            else:
                span = after.weight.shape[1] // units
                columns = (
                    chosen[:, None] * span
                    + torch.arange(span, device=chosen.device)[None]
                ).flatten()
                after.weight[:, columns] = 0.0
            for parameter, rows, cols in (
                (layer.weight, chosen, None),
                (layer.bias, chosen, None),
                (after.weight, None, columns),
            ):
                state = optimizer.state.get(parameter, {})
                for key in ("exp_avg", "exp_avg_sq"):
                    if key in state:
                        if rows is not None:
                            state[key][rows] = 0.0
                        else:
                            state[key][:, cols] = 0.0
            if initial is not None:
                names = [id(p) for p in network.parameters()]
                initial[names.index(id(layer.weight))][chosen] = fresh
                initial[names.index(id(layer.bias))][chosen] = 0.0
                initial[names.index(id(after.weight))][:, columns] = 0.0
            self.utility[index][chosen] = 0.0
            self.age[index][chosen] = 0

    def state(self) -> dict:
        """Return everything needed to continue, as tensors and numbers."""
        return {
            "utility": [u.cpu() for u in self.utility],
            "age": [a.cpu() for a in self.age],
            "pending": torch.tensor(self.pending, dtype=torch.float64),
            "generator": self.generator.get_state(),
        }

    def restore(self, saved: dict) -> None:
        """Continue from a state() result."""
        device = self.utility[0].device
        self.utility = [u.to(device) for u in saved["utility"]]
        self.age = [a.to(device) for a in saved["age"]]
        self.pending = [float(v) for v in saved["pending"]]
        self.generator.set_state(saved["generator"])
