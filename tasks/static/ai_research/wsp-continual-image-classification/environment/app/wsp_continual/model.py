"""CIFAR-scale ResNet-18 (11.2M parameters) for continual streaming image classification.

Output space: 81 classes total
  - 0..39:  Stage-0 pretrained base classes (40 real natural CIFAR-100 categories)
  - 40..79: 4 sequential continual class-incremental sessions (10 unseen classes per session)
  - 80:     Continual visual inspection rule-revision class (anomalous / reject defect alert)
"""

from __future__ import annotations

import hashlib
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

NUM_BASE_CLASSES = 40
NUM_TOTAL_CLASSES = 81  # 40 base + 40 incremental + 1 inspection anomaly class

# Standard CIFAR-100 normalization constants (applied inside model.forward so raw [0, 1] RGB
# tensors can be fed directly into the CNN and RGB affine transforms fold cleanly into conv1).
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)


class BasicBlock(nn.Module):
    expansion = 1

    def __init__(self, in_planes: int, planes: int, stride: int = 1):
        super().__init__()
        self.conv1 = nn.Conv2d(
            in_planes, planes, kernel_size=3, stride=stride, padding=1, bias=False
        )
        self.bn1 = nn.BatchNorm2d(planes)
        self.conv2 = nn.Conv2d(
            planes, planes, kernel_size=3, stride=1, padding=1, bias=False
        )
        self.bn2 = nn.BatchNorm2d(planes)

        self.shortcut = nn.Sequential()
        if stride != 1 or in_planes != planes:
            self.shortcut = nn.Sequential(
                nn.Conv2d(in_planes, planes, kernel_size=1, stride=stride, bias=False),
                nn.BatchNorm2d(planes),
            )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = F.relu(self.bn1(self.conv1(x)))
        out = self.bn2(self.conv2(out))
        out = out + self.shortcut(x)
        return F.relu(out)


class CIFARResNet18(nn.Module):
    """Standard 11.2M-parameter CIFAR ResNet-18 accepting float32 RGB tensors in [0, 1].

    Note: `conv1` has `bias=True` (initialized cleanly) so closed-form RGB affine/whitening
    transforms `x_corr = A @ x + b` can be folded directly into `(conv1.weight, conv1.bias)`
    without changing the architecture.
    """

    def __init__(self, num_classes: int = NUM_TOTAL_CLASSES):
        super().__init__()
        self.num_classes = int(num_classes)
        self.in_planes = 64
        self.register_buffer("input_mean", torch.tensor(CIFAR_MEAN).view(1, 3, 1, 1))
        self.register_buffer("input_std", torch.tensor(CIFAR_STD).view(1, 3, 1, 1))

        self.conv1 = nn.Conv2d(3, 64, kernel_size=3, stride=1, padding=1, bias=True)
        self.bn1 = nn.BatchNorm2d(64)
        self.layer1 = self._make_layer(64, 2, stride=1)
        self.layer2 = self._make_layer(128, 2, stride=2)
        self.layer3 = self._make_layer(256, 2, stride=2)
        self.layer4 = self._make_layer(512, 2, stride=2)
        self.fc = nn.Linear(512, self.num_classes, bias=True)

    def _make_layer(self, planes: int, num_blocks: int, stride: int) -> nn.Sequential:
        strides = [stride] + [1] * (num_blocks - 1)
        layers = []
        for s in strides:
            layers.append(BasicBlock(self.in_planes, planes, stride=s))
            self.in_planes = planes
        return nn.Sequential(*layers)

    def forward_features(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        xn = (x - self.input_mean) / self.input_std
        c1 = F.relu(self.bn1(self.conv1(xn)))
        l1 = self.layer1(c1)
        l2 = self.layer2(l1)
        l3 = self.layer3(l2)
        l4 = self.layer4(l3)
        penult = F.adaptive_avg_pool2d(l4, (1, 1)).flatten(1)  # [N, 512]
        logits = self.fc(penult)  # [N, num_classes]
        return {
            "c1": c1,
            "l1": l1,
            "l2": l2,
            "l3": l3,
            "l4": l4,
            "penult": penult,
            "logits": logits,
        }

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.forward_features(x)["logits"]


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_checkpoint(
    path: str, map_location: str = "cpu"
) -> tuple[CIFARResNet18, dict[str, Any]]:
    payload = torch.load(path, map_location=map_location, weights_only=True)
    num_classes = int(payload.get("num_classes", NUM_TOTAL_CLASSES))
    model = CIFARResNet18(num_classes=num_classes)
    sd = {
        k: v.float() if v.is_floating_point() else v
        for k, v in payload["state_dict"].items()
    }
    model.load_state_dict(sd, strict=True)
    model.eval()
    return model, payload
