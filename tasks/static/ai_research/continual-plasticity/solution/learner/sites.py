"""The places in the ResNet-18 where a ReLU follows a batch norm."""

from dataclasses import dataclass

from incremental_cifar.resnet import ResNet18
from torch import nn


@dataclass(frozen=True)
class ActivationSite:
    """One ReLU of the network and the batch norm that feeds it.

    Attributes:
        name: State-dict prefix of the batch norm, for example ``blocks.3.bn2``.
        norm: The network's own batch-norm module. Its shift (``bias``) is
            where the site's load-balancing shift is folded.
        channels: Number of channels, one shift each.
    """

    name: str
    norm: nn.BatchNorm2d
    channels: int


def activation_sites(net: ResNet18) -> tuple[ActivationSite, ...]:
    """List the network's 17 ReLU inputs in depth order.

    The order is the stem, then for each residual block its first ReLU
    (after ``bn1``) and its second (after ``bn2`` plus the shortcut).
    :func:`learner.forward.balanced_forward` numbers the sites the same way.

    The second ReLU of a block acts on ``bn2(...) + shortcut``. Adding a
    per-channel constant to that sum is the same as adding it to the shift of
    ``bn2``, so ``bn2`` is the site's batch norm.

    Args:
        net: The harness's network.

    Returns:
        The sites; 3,904 channels in total for the standard widths.
    """
    named: list[tuple[str, nn.BatchNorm2d]] = [("bn1", net.bn1)]
    for index, block in enumerate(net.blocks):
        named.append((f"blocks.{index}.bn1", block.bn1))
        named.append((f"blocks.{index}.bn2", block.bn2))
    return tuple(ActivationSite(name, norm, norm.num_features) for name, norm in named)
