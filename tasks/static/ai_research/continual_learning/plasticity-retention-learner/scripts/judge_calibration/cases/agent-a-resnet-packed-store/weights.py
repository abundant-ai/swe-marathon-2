"""Weight-space controls that preserve the fixed network architecture."""

import math

import torch


@torch.no_grad()
def enable_seen_outputs(network, seen, new) -> None:
    """Represent the set of available classes in the existing head bias itself."""
    unseen = [label for label in range(network.head.out_features) if label not in seen]
    network.head.bias[unseen] = -1000
    network.head.bias[sorted(new)] = 0


@torch.no_grad()
def constrain_convs(network, optimizer) -> None:
    """Bound BN-preceding filter norms and transform Adam moments with the weights."""
    for layer in network.modules():
        if not isinstance(layer, torch.nn.Conv2d):
            continue
        weight = layer.weight
        state = optimizer.state[weight]
        norms = weight.square().sum(dim=(1, 2, 3), keepdim=True).sqrt()
        scale = (math.sqrt(1 / 3) / norms.clamp_min(1e-8)).clamp_max_(1)
        weight.mul_(scale)
        state["exp_avg"].div_(scale)
        state["exp_avg_sq"].div_(scale.square())
