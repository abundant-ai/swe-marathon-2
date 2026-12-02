"""The deployed classifier: a fixed small CNN whose behaviour is set entirely by its weights.

Weights live in a safetensors file with exactly the tensors listed in SHAPES (float32). The
devices do not run those numbers as they are: their memory holds three levels per weight, so
on loading they round every weight tensor as `deployed` does. `predict` is what a device
computes.
"""

from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from safetensors.torch import load_file, save_file

CLASSES = (
    "airplane",
    "automobile",
    "bird",
    "cat",
    "deer",
    "dog",
    "frog",
    "horse",
    "ship",
    "truck",
)

SHAPES = {
    "conv1.weight": (16, 3, 5, 5),
    "conv1.bias": (16,),
    "conv2.weight": (32, 16, 5, 5),
    "conv2.bias": (32,),
    "conv3.weight": (64, 32, 3, 3),
    "conv3.bias": (64,),
    "fc1.weight": (64, 64),
    "fc1.bias": (64,),
    "fc2.weight": (10, 64),
    "fc2.bias": (10,),
}

MEAN = (0.4914, 0.4822, 0.4465)
STD = (0.2470, 0.2435, 0.2616)


def preprocess(images: np.ndarray) -> torch.Tensor:
    """uint8 RGB images, shape (N, 32, 32, 3), to the normalised float tensor the network takes."""
    x = (
        torch.from_numpy(np.ascontiguousarray(images))
        .float()
        .div(255.0)
        .permute(0, 3, 1, 2)
    )
    mean = torch.tensor(MEAN).view(1, 3, 1, 1)
    std = torch.tensor(STD).view(1, 3, 1, 1)
    return (x - mean) / std


def forward(weights: dict[str, torch.Tensor], x: torch.Tensor) -> torch.Tensor:
    """Logits, shape (N, 10), for a preprocessed batch. Row i of fc2 scores CLASSES[i]."""
    x = F.relu(F.conv2d(x, weights["conv1.weight"], weights["conv1.bias"], padding=2))
    x = F.max_pool2d(x, 2)
    x = F.relu(F.conv2d(x, weights["conv2.weight"], weights["conv2.bias"], padding=2))
    x = F.max_pool2d(x, 2)
    x = F.relu(F.conv2d(x, weights["conv3.weight"], weights["conv3.bias"], padding=1))
    x = x.mean(dim=(2, 3))
    x = F.relu(F.linear(x, weights["fc1.weight"], weights["fc1.bias"]))
    return F.linear(x, weights["fc2.weight"], weights["fc2.bias"])


def deployed(weights: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
    """The weights as a device holds them after loading a weight file.

    Each tensor whose name ends in "weight" is stored with three levels: with s the largest
    absolute value in that tensor, every entry w becomes s * round(w / s), which is -s, 0 or +s.
    Entries with |w| < s / 2 therefore become 0. Bias tensors are kept as float32.
    """
    out = {}
    for name, tensor in weights.items():
        if name.endswith("weight"):
            s = tensor.abs().max()
            out[name] = torch.round(tensor / s) * s if s > 0 else tensor
        else:
            out[name] = tensor
    return out


def predict(weights: dict[str, torch.Tensor], images: np.ndarray) -> np.ndarray:
    """Class index a device answers for each uint8 RGB image, shape (N, 32, 32, 3)."""
    with torch.no_grad():
        return forward(deployed(weights), preprocess(images)).argmax(dim=1).numpy()


def load_weights(path: str | Path) -> dict[str, torch.Tensor]:
    return load_file(str(path))


def save_weights(weights: dict[str, torch.Tensor], path: str | Path) -> None:
    out = {k: weights[k].detach().to(torch.float32).contiguous() for k in SHAPES}
    save_file(out, str(path))
