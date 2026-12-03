"""The fixed network of the task, and helpers to load, save and evaluate its weights.

ResNet-18 for 32x32 images with 100 outputs; every convolution has a bias. A weight file is the network's
`state_dict()` saved with `torch.save`. The grader loads it into a fresh copy of `Net` with
`load_state_dict(strict=True)` and takes the argmax over all 100 logits.
"""

from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

CLASSES = 100
MEAN = (0.5071, 0.4865, 0.4409)
STD = (0.2673, 0.2564, 0.2762)
WIDTHS = (
    (64, 64, 1),
    (64, 64, 1),
    (64, 128, 2),
    (128, 128, 1),
    (128, 256, 2),
    (256, 256, 1),
    (256, 512, 2),
    (512, 512, 1),
)


class Block(nn.Module):
    """A residual block: two 3x3 convolutions with batch norm, and a 1x1 shortcut when the shape changes."""

    def __init__(self, cin: int, cout: int, stride: int) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(cin, cout, 3, stride, 1)
        self.bn1 = nn.BatchNorm2d(cout)
        self.conv2 = nn.Conv2d(cout, cout, 3, 1, 1)
        self.bn2 = nn.BatchNorm2d(cout)
        self.short = None
        if stride != 1 or cin != cout:
            self.short = nn.Sequential(nn.Conv2d(cin, cout, 1, stride), nn.BatchNorm2d(cout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Block output. The inner activation (after bn1 and ReLU) is kept in `self.inner`, the output in
        `self.out`."""
        self.inner = F.relu(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(self.inner))
        self.out = F.relu(out + (x if self.short is None else self.short(x)))
        return self.out


class Net(nn.Module):
    """The fixed network: a 3x3 stem, eight residual blocks, global average pooling and a linear layer."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(3, 64, 3, 1, 1)
        self.bn1 = nn.BatchNorm2d(64)
        self.blocks = nn.ModuleList([Block(*w) for w in WIDTHS])
        self.fc = nn.Linear(512, CLASSES)
        init_network(self)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Logits [N, 100] for normalised images [N, 3, 32, 32].

        Kept for learners that want them: `self.stem` (the activation after the first convolution),
        `self.blocks[i].inner` and `self.blocks[i].out` (the inner activation and the output of each block)
        and `self.features` (the 512 pooled activations that feed the linear layer).
        """
        x = self.stem = F.relu(self.bn1(self.conv1(x)))
        for block in self.blocks:
            x = block(x)
        self.features = x.mean(dim=(2, 3))
        return self.fc(self.features)


def init_network(net: nn.Module) -> None:
    """Initial distribution: Kaiming-normal weights (gain for ReLU in the convolutions, 1 in the linear
    layer), zero biases, batch-norm scale 1 and shift 0. Running statistics are left as they are."""
    for m in net.modules():
        if isinstance(m, nn.Conv2d):
            nn.init.kaiming_normal_(m.weight, nonlinearity="relu")
            nn.init.zeros_(m.bias)
        elif isinstance(m, nn.Linear):
            nn.init.kaiming_normal_(m.weight, nonlinearity="linear")
            nn.init.zeros_(m.bias)
        elif isinstance(m, nn.BatchNorm2d):
            nn.init.ones_(m.weight)
            nn.init.zeros_(m.bias)


def normalise(images: np.ndarray, device: str = "cpu") -> torch.Tensor:
    """uint8 images [N, 32, 32, 3] to normalised float tensors [N, 3, 32, 32]."""
    mean = torch.tensor(MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(STD, device=device).view(1, 3, 1, 1)
    return ((torch.from_numpy(images).to(device).permute(0, 3, 1, 2).float() / 255) - mean) / std


def load_weights(path: str | Path, device: str = "cpu") -> Net | None:
    """A fresh network holding a saved state dict, in evaluation mode, or None when the file does not fit
    the network or holds values that are not finite."""
    try:
        net = Net()
        net.load_state_dict(torch.load(path, map_location="cpu", weights_only=True), strict=True)
        if not all(bool(torch.isfinite(v).all()) for v in net.state_dict().values() if v.is_floating_point()):
            return None
    except Exception:  # noqa: BLE001 - any unloadable file is an invalid submission
        return None
    return net.to(device).eval()


def save_weights(net: Net, path: str | Path) -> None:
    """Write the network's state dict in the form the grader reads."""
    torch.save({k: v.detach().cpu().clone() for k, v in net.state_dict().items()}, path)


@torch.no_grad()
def accuracy(net: Net, images: np.ndarray, labels: np.ndarray) -> float:
    """Share of images whose highest logit, over all 100 classes, is the right class (evaluation mode)."""
    device = next(net.parameters()).device
    net.eval()
    hits = 0
    for i in range(0, len(labels), 500):
        logits = net(normalise(images[i : i + 500], str(device))).float()
        hits += int((logits.argmax(1).cpu() == torch.from_numpy(labels[i : i + 500])).sum())
    return hits / len(labels)
