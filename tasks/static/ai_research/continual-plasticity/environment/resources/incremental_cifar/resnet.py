"""ResNet-18 for 32x32 images, as used in the paper's CIFAR-100 experiment.

Adapted from the authors' modification of torchvision's ResNet
(https://github.com/shibhansh/loss-of-plasticity, MIT License, copyright 2024
Shibhansh Dohare; torchvision is BSD-3-Clause). Compared with torchvision's
ResNet-18: the first convolution is 3x3 with stride 1, the first max-pool is
removed, every convolution has a bias, and a forward pass can record the
hidden features.
"""

import torch
from torch import Tensor, nn

STAGE_WIDTHS: tuple[int, ...] = (64, 128, 256, 512)
BLOCKS_PER_STAGE = 2


class BasicBlock(nn.Module):
    """Two 3x3 convolutions with batch norm and an identity or 1x1 shortcut."""

    def __init__(self, in_planes: int, planes: int, stride: int) -> None:
        """Build one residual block.

        Args:
            in_planes: Channels of the block's input.
            planes: Channels of both convolutions and of the output.
            stride: Stride of the first convolution. A stride other than one,
                or a change in channel count, adds a 1x1 convolution with
                batch norm on the shortcut.
        """
        super().__init__()
        self.conv1 = nn.Conv2d(
            in_planes, planes, 3, stride=stride, padding=1, bias=True
        )
        self.bn1 = nn.BatchNorm2d(planes)
        self.relu = nn.ReLU(inplace=True)
        self.conv2 = nn.Conv2d(planes, planes, 3, stride=1, padding=1, bias=True)
        self.bn2 = nn.BatchNorm2d(planes)
        self.downsample: nn.Sequential | None = None
        if stride != 1 or in_planes != planes:
            self.downsample = nn.Sequential(
                nn.Conv2d(in_planes, planes, 1, stride=stride, bias=True),
                nn.BatchNorm2d(planes),
            )

    def forward(self, x: Tensor, features: list[Tensor] | None = None) -> Tensor:
        """Apply the block.

        Args:
            x: Input feature map, shape ``(batch, in_planes, h, w)``.
            features: When given, the output of each of the block's two ReLUs
                is appended to it, in order.

        Returns:
            The block's output after the final ReLU.
        """
        out = self.relu(self.bn1(self.conv1(x)))
        if features is not None:
            features.append(out)
        out = self.bn2(self.conv2(out))
        identity = x if self.downsample is None else self.downsample(x)
        out = self.relu(out + identity)
        if features is not None:
            features.append(out)
        return out


class ResNet18(nn.Module):
    """The fixed network of the problem."""

    def __init__(self, num_classes: int) -> None:
        """Build the network with PyTorch's default initialisation.

        Call :func:`initialize` afterwards for the experiment's initialisation.

        Args:
            num_classes: Number of outputs of the final linear layer.
        """
        super().__init__()
        self.conv1 = nn.Conv2d(3, STAGE_WIDTHS[0], 3, stride=1, padding=1, bias=True)
        self.bn1 = nn.BatchNorm2d(STAGE_WIDTHS[0])
        self.relu = nn.ReLU(inplace=True)
        blocks: list[BasicBlock] = []
        in_planes = STAGE_WIDTHS[0]
        for stage, planes in enumerate(STAGE_WIDTHS):
            for position in range(BLOCKS_PER_STAGE):
                stride = 2 if stage > 0 and position == 0 else 1
                blocks.append(BasicBlock(in_planes, planes, stride))
                in_planes = planes
        self.blocks = nn.ModuleList(blocks)
        self.output_pool = nn.AdaptiveAvgPool2d((1, 1))
        self.fc = nn.Linear(STAGE_WIDTHS[-1], num_classes)

    def forward(self, x: Tensor, features: list[Tensor] | None = None) -> Tensor:
        """Compute class logits.

        Args:
            x: Normalised images, shape ``(batch, 3, 32, 32)``.
            features: When given, receives the 17 hidden features of the pass
                in depth order: the output of the first ReLU, both ReLU
                outputs of every block except the last block's final one,
                and the pooled ``(batch, 512)`` representation that feeds the
                output layer. Recording does not change the logits.

        Returns:
            Logits for all ``num_classes`` outputs, shape ``(batch, num_classes)``.
        """
        out = self.relu(self.bn1(self.conv1(x)))
        if features is not None:
            features.append(out)
        for block in self.blocks:
            out = block(out, features)
        if features is not None:
            features.pop()
        out = torch.flatten(self.output_pool(out), 1)
        if features is not None:
            features.append(out)
        return self.fc(out)


def initialize(module: nn.Module) -> None:
    """Apply the experiment's initialisation to one module, in place.

    Use ``net.apply(initialize)`` for a whole network, or call it on a single
    layer to reinitialise that layer. Convolution and linear weights are drawn
    from Kaiming normal distributions (ReLU gain for convolutions, linear gain
    for the output layer) and their biases set to zero. Batch norm scales are
    set to one and shifts to zero; running statistics are left unchanged.
    Draws come from ``torch``'s global generator.

    Args:
        module: Any module; types other than those above are ignored.
    """
    if isinstance(module, nn.Conv2d):
        nn.init.kaiming_normal_(module.weight, nonlinearity="relu")
        nn.init.zeros_(module.bias)
    elif isinstance(module, nn.Linear):
        nn.init.kaiming_normal_(module.weight, nonlinearity="linear")
        nn.init.zeros_(module.bias)
    elif isinstance(module, nn.BatchNorm2d):
        nn.init.ones_(module.weight)
        nn.init.zeros_(module.bias)


def build_resnet18(num_classes: int) -> ResNet18:
    """Create the network with the experiment's initialisation.

    Args:
        num_classes: Number of outputs.

    Returns:
        A new network on the CPU in training mode, initialised with draws
        from ``torch``'s global generator.
    """
    net = ResNet18(num_classes)
    net.apply(initialize)
    return net
