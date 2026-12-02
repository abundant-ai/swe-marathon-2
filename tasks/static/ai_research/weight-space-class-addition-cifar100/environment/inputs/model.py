"""The network of this task: ResNet-18 for 32x32 images at half width, 100 outputs.

A weight file holds the float tensors of `Net().state_dict()` under the same names (the integer
`num_batches_tracked` counters of the batch-norm layers are left out). The verifier loads a file into `Net()`
and runs it in evaluation mode, so the stored batch-norm running means and variances are used. Input: the
image as float in [0, 1], [N, 3, 32, 32] (channel, row, column), normalised inside `forward` with MEAN and STD.
"""

import torch
import torch.nn.functional as F
from torch import nn

WIDTH = 32
CLASSES = 100
MEAN = (0.507, 0.487, 0.441)
STD = (0.267, 0.256, 0.276)


class Block(nn.Module):
    """Two 3x3 convolutions with batch norm and a shortcut (1x1 convolution when the shape changes)."""

    def __init__(self, cin: int, cout: int, stride: int) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(cin, cout, 3, stride, 1, bias=False)
        self.bn1 = nn.BatchNorm2d(cout)
        self.conv2 = nn.Conv2d(cout, cout, 3, 1, 1, bias=False)
        self.bn2 = nn.BatchNorm2d(cout)
        self.shortcut = nn.Sequential()
        if stride != 1 or cin != cout:
            self.shortcut = nn.Sequential(nn.Conv2d(cin, cout, 1, stride, bias=False), nn.BatchNorm2d(cout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """relu(bn2(conv2(relu(bn1(conv1(x))))) + shortcut(x))."""
        out = F.relu(self.bn1(self.conv1(x)))
        return F.relu(self.bn2(self.conv2(out)) + self.shortcut(x))


class Net(nn.Module):
    """3x3 stem, eight blocks (widths 32, 32, 64, 64, 128, 128, 256, 256), global average pool, linear."""

    def __init__(self) -> None:
        super().__init__()
        w = WIDTH
        self.conv1 = nn.Conv2d(3, w, 3, 1, 1, bias=False)
        self.bn1 = nn.BatchNorm2d(w)
        plan = [(w, 1), (w, 1), (2 * w, 2), (2 * w, 1), (4 * w, 2), (4 * w, 1), (8 * w, 2), (8 * w, 1)]
        blocks, cin = [], w
        for cout, stride in plan:
            blocks.append(Block(cin, cout, stride))
            cin = cout
        self.layers = nn.Sequential(*blocks)
        self.fc = nn.Linear(cin, CLASSES)
        self.register_buffer("mean", torch.tensor(MEAN).view(1, 3, 1, 1), persistent=False)
        self.register_buffer("std", torch.tensor(STD).view(1, 3, 1, 1), persistent=False)

    def features(self, x: torch.Tensor) -> torch.Tensor:
        """The 256 pooled activations that feed the last layer; x is in [0, 1]."""
        x = (x - self.mean) / self.std
        return self.layers(F.relu(self.bn1(self.conv1(x)))).mean(dim=(2, 3))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """The 100 logits."""
        return self.fc(self.features(x))


def float_state(net: nn.Module) -> dict[str, torch.Tensor]:
    """The tensors a weight file must hold: the state dict without the integer counters."""
    return {k: v.detach().float().cpu().contiguous() for k, v in net.state_dict().items() if v.is_floating_point()}
