"""Selective re-initialisation: keeping hidden units useful for the whole stream.

A network that keeps taking gradient steps on a stream of changing tasks
drifts into a state where many units contribute almost nothing; once that
happens the remaining units cannot take up the new classes and the network
stops learning.  This unit scores every hidden unit by how much it
contributes and periodically replaces the least useful ones with fresh
random weights, so the network can always recruit new capacity.  It touches
parameter values only; no layer, and no parameter, is added.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import torch
from torch import nn

from plasticity_retention_learner.config import LearnerConfig


@dataclass
class Edge:
    """A block of one parameter that a set of units occupies.

    Attributes:
        parameter: The parameter holding the block.
        dim: Dimension the units are laid out along.
        unit_size: Consecutive entries along ``dim`` that one unit owns.
        zero: When True the block is zeroed instead of re-initialised.
    """

    parameter: nn.Parameter
    dim: int
    unit_size: int = 1
    zero: bool = False

    def indices(self, units: torch.Tensor) -> torch.Tensor:
        """Return the scalar indices along ``dim`` owned by the units."""
        if self.unit_size == 1:
            return units
        span = torch.arange(self.unit_size, device=units.device)
        return (units.reshape(-1, 1) * self.unit_size + span).reshape(-1)

    def fan_in(self) -> float:
        """Return the number of incoming weights of one unit."""
        return float(self.parameter.numel() // self.parameter.shape[self.dim])


@dataclass
class UnitGroup:
    """The output units of one hidden layer.

    Attributes:
        norm: Module whose output feeds the layer's activation.
        size: Number of units.
        conv: Whether the units are convolution channels.
        inbound: Edges re-initialised with fresh random values.
        outbound: Edges zeroed so a fresh unit starts silent.
        utility: Running average of each unit's contribution.
        activation: Name of the activation applied after ``norm``.
    """

    norm: nn.Module
    size: int
    conv: bool
    inbound: list[Edge] = field(default_factory=list)
    outbound: list[Edge] = field(default_factory=list)
    utility: torch.Tensor | None = None
    activation: str = "relu"


def build_groups(
    network: nn.Module,
    config: LearnerConfig,
    feature_size: int,
) -> list[UnitGroup]:
    """Lay out the hidden layers of the supplied network family.

    Args:
        network: An Mlp or Cnn built by build_network.
        config: The learner's hyper-parameters.
        feature_size: Entries one convolution channel contributes once the
            convolution stack is flattened; ignored for an Mlp.

    Returns:
        One group per hidden layer that may be re-initialised, in order.
    """
    groups: list[UnitGroup] = []
    convs = list(getattr(network, "convs", []))
    hidden = list(network.hidden)
    if convs and not config.reinit_hidden_only:
        for index, (conv, norm) in enumerate(
            zip(convs, network.conv_norms, strict=True)
        ):
            group = UnitGroup(
                norm, conv.out_channels, True, activation=config.activation
            )
            group.inbound.append(Edge(conv.weight, 0))
            if index + 1 < len(convs):
                group.outbound.append(Edge(convs[index + 1].weight, 1))
            else:
                group.outbound.append(Edge(hidden[0].weight, 1, feature_size))
            if conv.bias is not None:
                group.outbound.append(Edge(conv.bias, 0, zero=True))
            groups.append(group)
    for index, (layer, norm) in enumerate(
        zip(hidden, network.hidden_norms, strict=True)
    ):
        group = UnitGroup(
            norm, layer.out_features, False, activation=config.activation
        )
        group.inbound.append(Edge(layer.weight, 0))
        following = hidden[index + 1] if index + 1 < len(hidden) else network.head
        group.outbound.append(Edge(following.weight, 1))
        if layer.bias is not None:
            group.outbound.append(Edge(layer.bias, 0, zero=True))
        groups.append(group)
    return groups


class SelectiveReinit:
    """Scores hidden units and replaces the least useful ones.

    Attributes:
        groups: The hidden layers that may be re-initialised.
    """

    def __init__(
        self,
        network: nn.Module,
        config: LearnerConfig,
        generator: torch.Generator,
        feature_size: int,
    ) -> None:
        """Attach activation hooks and prepare the utility averages.

        Args:
            network: The module to keep plastic.
            config: The learner's hyper-parameters.
            generator: Source of randomness for replacement weights.
            feature_size: Entries one convolution channel occupies once the
                convolution stack is flattened.
        """
        self.config = config
        self.generator = generator
        self.groups = build_groups(network, config, feature_size)
        self._handles: list[torch.utils.hooks.RemovableHandle] = []
        if config.reinit_every <= 0:
            # Nothing is ever replaced, so do not pay for the hooks.
            for group in self.groups:
                group.utility = torch.zeros(group.size)
            return
        for group in self.groups:
            group.utility = torch.zeros(
                group.size, device=group.inbound[0].parameter.device
            )
            self._handles.append(group.norm.register_forward_hook(self._hook(group)))

    def _hook(self, group: UnitGroup):
        """Return a forward hook that folds one activation into the average."""

        def hook(_module, _inputs, output: torch.Tensor) -> None:
            with torch.no_grad():
                score = output.detach()
                if group.activation == "relu":
                    score = score.clamp_min(0.0)
                if score.dim() == 4:
                    score = score.abs().mean(dim=(0, 2, 3))
                else:
                    score = score.abs().mean(dim=0)
                score = score.reshape(-1).to(group.utility.dtype)
                decay = self.config.reinit_decay
                group.utility.mul_(decay).add_(score, alpha=1.0 - decay)

        return hook

    @torch.no_grad()
    def maybe_reinit(self, optimizer: torch.optim.Optimizer) -> int:
        """Replace the least useful units of every group.

        Args:
            optimizer: Optimizer whose statistics for the replaced blocks are
                reset, so stale momentum cannot undo a fresh unit.

        Returns:
            How many units were replaced in total.
        """
        config = self.config
        if config.reinit_every <= 0 or config.reinit_rate <= 0.0:
            return 0
        replaced = 0
        for group in self.groups:
            utility = group.utility
            count = max(1, int(round(config.reinit_rate * group.size)))
            threshold = config.reinit_threshold * float(utility.mean())
            candidates = torch.nonzero(utility < threshold).reshape(-1)
            if candidates.numel() == 0:
                continue
            if candidates.numel() > count:
                order = torch.argsort(utility[candidates])[:count]
                candidates = candidates[order]
            self._replace(group, candidates, optimizer)
            replaced += int(candidates.numel())
        return replaced

    def _replace(
        self,
        group: UnitGroup,
        units: torch.Tensor,
        optimizer: torch.optim.Optimizer,
    ) -> None:
        """Give a set of units fresh incoming weights and silent outgoing ones."""
        for edge in group.inbound:
            parameter = edge.parameter
            selected = edge.indices(units.to(parameter.device))
            shape = list(parameter.shape)
            shape[edge.dim] = selected.numel()
            bound = 1.0 / max(1.0, edge.fan_in()) ** 0.5
            noise = torch.empty(
                shape, device=parameter.device, dtype=parameter.dtype
            ).uniform_(-bound, bound, generator=self.generator)
            parameter.index_copy_(edge.dim, selected, noise)
            self._reset_moment(optimizer, parameter, edge.dim, selected)
        for edge in group.outbound:
            parameter = edge.parameter
            selected = edge.indices(units.to(parameter.device))
            parameter.index_fill_(edge.dim, selected, 0.0)
            self._reset_moment(optimizer, parameter, edge.dim, selected)
        group.utility[units] = 0.0

    @staticmethod
    def _reset_moment(
        optimizer: torch.optim.Optimizer,
        parameter: nn.Parameter,
        dim: int,
        indices: torch.Tensor,
    ) -> None:
        """Zero the optimizer statistics of the given parameter block."""
        for state in optimizer.state.values():
            for key in ("exp_avg", "exp_avg_sq", "momentum_buffer"):
                tensor = state.get(key)
                if isinstance(tensor, torch.Tensor) and tensor.shape == parameter.shape:
                    index = [slice(None)] * tensor.dim()
                    index[dim] = indices
                    tensor[tuple(index)] = 0.0

    def state_dict(self) -> dict:
        """Return the utility averages for a checkpoint."""
        return {
            f"utility_{index}": group.utility.detach().cpu().clone()
            for index, group in enumerate(self.groups)
        }

    def load_state_dict(self, saved: dict) -> None:
        """Restore the utility averages from a checkpoint entry.

        Args:
            saved: A dict written by :meth:`state_dict`.
        """
        for index, group in enumerate(self.groups):
            key = f"utility_{index}"
            if key in saved:
                group.utility = saved[key].clone().to(
                    group.inbound[0].parameter.device
                )
