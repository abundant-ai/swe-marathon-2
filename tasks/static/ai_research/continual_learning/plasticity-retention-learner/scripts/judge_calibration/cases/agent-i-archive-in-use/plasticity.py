"""Continual-backprop unit replacement: keeps the network able to keep learning.

A unit that stops contributing to the output is replaced by a fresh one.  The
rule follows Dohare et al., "Loss of plasticity in deep continual learning"
(Nature, 2024): every hidden unit carries a running average of its usefulness,
the product of how strongly it fires and how large its outgoing weights are,
and the least useful units are reinitialised from the initial weight
distribution.  Only per-unit numbers are carried, never statistics of a class.
"""

from __future__ import annotations

import torch
from torch import nn

from .net import UnitLayer

# Running average of a unit's usefulness, and how fast it follows a change.
UTILITY_DECAY: float = 0.99
# Share of a layer's units replaced per step, and how often the rule runs.
REPLACEMENT_RATE: float = 1e-4
REPLACEMENT_INTERVAL: int = 1


class UnitReplacement:
    """Tracks unit usefulness and reinitialises the least useful units."""

    def __init__(
        self,
        layers: list[UnitLayer],
        device: str,
        decay: float = UTILITY_DECAY,
        rate: float = REPLACEMENT_RATE,
        interval: int = REPLACEMENT_INTERVAL,
    ) -> None:
        """Set up the rule for the hidden layers of a network.

        Args:
            layers: One entry per hidden layer, from Net.unit_layers().
            device: Torch device the utility numbers live on.
            decay: Weight of the old average when a unit's usefulness is updated.
            rate: Share of a layer's units replaced per step, on average.
            interval: Steps between two runs of the rule.
        """
        self.layers = layers
        self.decay = decay
        self.rate = rate
        self.interval = interval
        self.device = device
        self.utility = [torch.zeros(layer.count, device=device) for layer in layers]
        # Spread of the initial incoming weights, kept so a fresh unit is drawn
        # from the same distribution the network started with.
        self.incoming_scale = [
            float(layer.incoming.detach().std()) for layer in layers
        ]
        self.partial = [0.0 for _ in layers]
        self.steps = 0

    @torch.no_grad()
    def update(self, activations: list[torch.Tensor]) -> None:
        """Fold one step's activations into every unit's usefulness.

        Args:
            activations: One post-activation tensor per hidden layer, in the
                order Net.unit_layers() returns them.
        """
        for index, (layer, activation) in enumerate(
            zip(self.layers, activations, strict=True)
        ):
            firing = activation.detach().abs().mean(dim=(0, 2, 3))
            outgoing = layer.outgoing.detach().abs()
            dims = [dim for dim in range(outgoing.dim()) if dim != layer.out_dim]
            strength = outgoing.sum(dim=dims)
            self.utility[index].mul_(self.decay).add_(
                firing * strength, alpha=1.0 - self.decay
            )

    @torch.no_grad()
    def step(self, optimizer: torch.optim.Optimizer, generator: torch.Generator) -> None:
        """Run the rule: replace the least useful units of every hidden layer.

        Args:
            optimizer: The optimizer whose per-parameter state is cleared for
                the replaced units.
            generator: Source of randomness for the fresh weights.
        """
        self.steps += 1
        if self.steps % self.interval:
            return
        state = optimizer.state
        chosen_units: list[torch.Tensor] = []
        for index, layer in enumerate(self.layers):
            self.partial[index] += layer.count * self.rate
            count = int(self.partial[index])
            self.partial[index] -= count
            count = min(count, layer.count)
            if count <= 0:
                chosen_units.append(torch.zeros(0, dtype=torch.long))
                continue
            chosen = torch.topk(self.utility[index], count, largest=False).indices
            chosen_units.append(chosen)
            self._refill(index, layer, chosen, generator)
            self.utility[index][chosen] = self.utility[index].mean()
            for parameter, dim in (
                (layer.incoming, 0),
                (layer.norm_weight, 0),
                (layer.norm_bias, 0),
            ):
                self._clear(state, parameter, dim, chosen)
        # The outgoing weights are cut in a second pass, so that a unit filled
        # in above cannot leave a live weight on a unit that has just been cut.
        for layer, chosen in zip(self.layers, chosen_units, strict=True):
            if len(chosen):
                layer.outgoing.index_fill_(layer.out_dim, chosen, 0.0)
                self._clear(state, layer.outgoing, layer.out_dim, chosen)

    @staticmethod
    def _clear(
        state: dict, parameter: torch.Tensor, dim: int, chosen: torch.Tensor
    ) -> None:
        """Zero the optimizer's moments for the chosen slice of a parameter."""
        buffer = state.get(parameter)
        if not buffer:
            return
        for key in ("exp_avg", "exp_avg_sq"):
            if key in buffer:
                buffer[key].index_fill_(dim, chosen.to(buffer[key].device), 0.0)

    @torch.no_grad()
    def _refill(
        self,
        index: int,
        layer: UnitLayer,
        chosen: torch.Tensor,
        generator: torch.Generator,
    ) -> None:
        """Give the chosen units fresh incoming weights and no outgoing ones."""
        fresh = torch.randn(
            (len(chosen), *layer.incoming.shape[1:]), generator=generator
        )
        layer.incoming[chosen] = (fresh * self.incoming_scale[index]).to(
            layer.incoming.device
        )
        layer.norm_weight[chosen] = 1.0
        layer.norm_bias[chosen] = 0.0
