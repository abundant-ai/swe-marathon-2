"""SGD with momentum and an L2 penalty on weights only."""

import torch
from incremental_cifar.resnet import ResNet18

from learner.config import LoadBalancingConfig


def parameter_groups(
    net: ResNet18, weight_decay: float, decay_all_parameters: bool = False
) -> list[dict[str, object]]:
    """Split the parameters into a penalised and an unpenalised group.

    Convolution and linear weights have more than one dimension and are
    penalised. Biases and batch-norm scales and shifts have one dimension
    and are not, as in the paper. An L2 pull on a batch-norm shift would
    work against the load-balancing shift added right after it.

    Args:
        net: The network.
        weight_decay: L2 coefficient of the penalised group.
        decay_all_parameters: Penalise every parameter instead.

    Returns:
        Two optimiser groups: penalised first, unpenalised second.
    """
    parameters = list(net.parameters())
    decayed = [p for p in parameters if decay_all_parameters or p.ndim > 1]
    plain = [p for p in parameters if not (decay_all_parameters or p.ndim > 1)]
    return [
        {"params": decayed, "weight_decay": weight_decay},
        {"params": plain, "weight_decay": 0.0},
    ]


def build_optimizer(net: ResNet18, config: LoadBalancingConfig) -> torch.optim.SGD:
    """Create the optimiser over the network's parameters.

    Args:
        net: The network. Only its own parameters are optimised; the
            load-balancing shifts are not parameters.
        config: Supplies the step size, momentum and L2 settings.

    Returns:
        SGD with momentum.
    """
    return torch.optim.SGD(
        parameter_groups(net, config.weight_decay, config.decay_all_parameters),
        lr=config.step_size,
        momentum=config.momentum,
    )
