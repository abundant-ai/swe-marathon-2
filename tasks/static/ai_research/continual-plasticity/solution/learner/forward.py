"""The training-time forward pass: the harness's layers with shifted ReLU inputs."""

import torch
import torch.nn.functional as F
from incremental_cifar.resnet import ResNet18
from torch import Tensor

from learner.controller import FiringRateController


def balanced_forward(
    net: ResNet18, images: Tensor, controller: FiringRateController
) -> Tensor:
    """Compute logits with a per-channel shift added before every ReLU.

    Every convolution, batch norm, pooling and linear layer is the network's
    own module, called in the order of ``ResNet18.forward``. The only
    difference is the shift ``controller.shift`` adds to each ReLU input.
    With all shifts at zero the result equals ``net(images)``. Sites are
    numbered as in :func:`learner.sites.activation_sites`.

    The controller's statistics are updated only when ``net.training`` is set.

    Args:
        net: The harness's network.
        images: Normalised images, shape ``(batch, 3, 32, 32)``.
        controller: Holds the shifts of the 17 sites.

    Returns:
        Logits for all outputs, shape ``(batch, num_classes)``.
    """
    update = net.training
    out = _relu(controller.shift(0, net.bn1(net.conv1(images)), update))
    site = 1
    for block in net.blocks:
        hidden = _relu(controller.shift(site, block.bn1(block.conv1(out)), update))
        residual = block.bn2(block.conv2(hidden))
        identity = out if block.downsample is None else block.downsample(out)
        out = _relu(controller.shift(site + 1, residual + identity, update))
        site += 2
    return net.fc(torch.flatten(net.output_pool(out), 1))


def _relu(shifted: Tensor) -> Tensor:
    """Apply the ReLU in place, as the harness's network does.

    Args:
        shifted: A tensor newly made by ``FiringRateController.shift``; no
            other code holds it, so overwriting it is safe for autograd.

    Returns:
        The same tensor with negative entries set to zero.
    """
    return F.relu(shifted, inplace=True)
