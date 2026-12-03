"""Regenerative regularisation: a penalty that pulls weights toward their initial values.

Follows L2 Init of Kumar, Marklund and Van Roy (arXiv 2308.11958).
"""

from __future__ import annotations

import torch
from plasticity_retention_runtime import StreamSpec, build_network


def initial_parameters(spec: StreamSpec, seed: int) -> list[torch.Tensor]:
    """Rebuild the initial weights of a learner from its seed.

    Args:
        spec: The stream's specification.
        seed: Seed the learner was created with.

    Returns:
        Detached copies of the parameters build_network gives under that seed,
        in parameter order.
    """
    torch.manual_seed(seed)
    return [p.detach().clone() for p in build_network(spec).parameters()]


def pull_to_initial(
    network: torch.nn.Module, initial: list[torch.Tensor], strength: float
) -> torch.Tensor:
    """Return strength times the squared distance of the weights from their start.

    Args:
        network: The network being trained.
        initial: Its initial parameters, in parameter order.
        strength: Weight of the penalty.

    Returns:
        A scalar tensor to add to the loss.
    """
    total = sum(
        ((p - start) ** 2).sum()
        for p, start in zip(network.parameters(), initial, strict=True)
    )
    return strength * total
