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


@torch.no_grad()
def add_pull_to_initial(
    network: torch.nn.Module, initial: list[torch.Tensor], strength: float
) -> None:
    """Add the gradient of the pull toward the initial weights to .grad.

    The penalty is strength times the squared distance of the weights from
    their start. Its gradient, 2 * strength * (weight - start), is added to
    each parameter's existing gradient in place, which costs less than
    building the penalty into the loss and gives the same step.

    Args:
        network: The network being trained. Every parameter must hold a
            gradient.
        initial: Its initial parameters, in parameter order.
        strength: Weight of the penalty.
    """
    for parameter, start in zip(network.parameters(), initial, strict=True):
        parameter.grad.add_(parameter - start, alpha=2.0 * strength)
