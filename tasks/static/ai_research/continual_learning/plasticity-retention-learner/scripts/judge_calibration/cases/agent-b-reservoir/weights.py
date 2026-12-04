"""Weight operations that are applied to the parameters directly.

These are the operations that are not gradient steps: rescaling the head,
forcing its bias away, and pulling weights back towards their initial values.
They are kept apart from the update rule because they can be tested on their
own and because the report ablates them one at a time.
"""

from __future__ import annotations

import torch
from torch import nn


def snapshot(network: nn.Module) -> dict[str, torch.Tensor]:
    """Return a detached copy of every parameter of a network."""
    return {
        name: parameter.detach().clone()
        for name, parameter in network.named_parameters()
    }


@torch.no_grad()
def normalize_head(head: nn.Linear, norm: float, bias: bool | None = None) -> None:
    """Rescale every row of the head weights to a fixed norm.

    A classifier whose rows all have the same norm cannot make one class win
    by growing its weight vector, which is what a stream of fresh classes
    otherwise encourages.  Normalising after every step keeps the rows on the
    same scale for the whole stream.

    Args:
        head: The linear head of the network.
        norm: Target norm of every row; zero leaves the weights alone.
        bias: When False the bias is zeroed; None leaves it alone.
    """
    if norm > 0.0:
        weight = head.weight
        scaled = torch.nn.functional.normalize(weight.detach(), dim=1) * norm
        weight.copy_(scaled)
    if bias is False and head.bias is not None:
        head.bias.detach().zero_()


@torch.no_grad()
def shrink_toward(
    network: nn.Module, reference: dict[str, torch.Tensor], fraction: float
) -> None:
    """Move every parameter a fraction of the way back to its initial value.

    Pulling the weights towards their initialisation is a cheap way to keep
    the network from drifting into a region where its gradients vanish.

    Args:
        network: The module to modify.
        reference: Initial parameter values, as returned by :func:`snapshot`.
        fraction: Fraction of the distance to the reference to close; zero
            does nothing.
    """
    if fraction <= 0.0:
        return
    for name, parameter in network.named_parameters():
        parameter.mul_(1.0 - fraction).add_(
            reference[name].to(parameter.device), alpha=fraction
        )
