"""Class-incremental CIFAR-100: the fixed protocol a learner is run through.

The protocol is the class-incremental CIFAR-100 experiment of Dohare et al., "Loss of plasticity in deep
continual learning" (Nature 2024), following the authors' code (github.com/shibhansh/loss-of-plasticity,
lop/incremental_cifar):

- The network is ResNet-18 for 32x32 images with 100 outputs; every convolution has a bias.
- Classes arrive five at a time: 5, 10, ..., 100, in an order drawn from the seed.
- At every increment the network is trained for EPOCHS epochs on all training images of all classes
  available so far (450 per class; the first 50 of each class in the file are held out for validation).
- Mini-batches of 90 images, after per-channel normalisation; each image is randomly flipped, cropped at
  random from a copy padded by 4 pixels of reflection, and rotated by 0 to 15 degrees.
- Nothing in the network is reset when classes arrive. Outputs of classes not yet seen are masked out.
- After every epoch the network is evaluated on the validation images of the available classes. The weights
  with the best validation accuracy of the increment are the result of that increment: they are saved, and
  the next increment starts from them.

What a learner decides is how the weights change: `Learner.update` receives each mini-batch and must change
the network's parameters in place. Everything else above is fixed.

The learner object is rebuilt at the start of every increment (each increment may run in its own process).
Anything it wants to carry over belongs in the directory it is given.

usage: python protocol.py LEARNER.py SEED OUT_DIR [--epochs N] [--data PATH] [--increment K] [--last K]
"""

import argparse
import importlib.util
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

CLASSES = 100
CLASSES_PER_INCREMENT = 5
INCREMENTS = 20
EPOCHS = 200
BATCH = 90
VALIDATION_PER_CLASS = 50
DATA = "/app/data/cifar100_train.npz"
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


def class_order(seed: int) -> np.ndarray:
    """The order in which the hundred classes arrive for a seed."""
    return np.random.default_rng(seed).permutation(CLASSES)


def normalise(images: np.ndarray, device: str) -> torch.Tensor:
    """uint8 images [N, 32, 32, 3] to normalised float tensors [N, 3, 32, 32] on the device."""
    mean = torch.tensor(MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(STD, device=device).view(1, 3, 1, 1)
    return ((torch.from_numpy(images).to(device).permute(0, 3, 1, 2).float() / 255) - mean) / std


def load_split(data: str, seed: int, device: str) -> dict[str, torch.Tensor]:
    """Load the training file and split it into training and validation images for a seed.

    Args:
        data: npz with `images` uint8 [N, 32, 32, 3] and `labels` int64 [N]. It may hold only some of the
            classes; the split of a class does not depend on the others.
        seed: Unused; the first 50 images of each class in the file are held out for validation.
        device: Where the tensors are placed.

    Returns:
        Normalised image tensors and label tensors under the keys train_x, train_y, val_x, val_y.
    """
    d = np.load(data)
    images, labels = d["images"], d["labels"]
    held = np.zeros(len(labels), dtype=bool)
    for c in np.unique(labels):
        held[np.flatnonzero(labels == c)[:VALIDATION_PER_CLASS]] = True
    return {
        "train_x": normalise(images[~held], device),
        "train_y": torch.from_numpy(labels[~held]).to(device).long(),
        "val_x": normalise(images[held], device),
        "val_y": torch.from_numpy(labels[held]).to(device).long(),
    }


def augment(x: torch.Tensor) -> torch.Tensor:
    """Random horizontal flip, random 32x32 crop from a reflection-padded copy, then a counter-clockwise
    rotation by 0 to 15 degrees with nearest-pixel sampling and zeros outside the image."""
    n, device = len(x), x.device
    x = torch.where(torch.rand(n, 1, 1, 1, device=device) < 0.5, x.flip(3), x)
    padded = F.pad(x, (4, 4, 4, 4), mode="reflect")
    base = torch.arange(32, device=device)
    rows = (torch.randint(0, 9, (n, 1), device=device) + base).view(n, 1, 32, 1)
    cols = (torch.randint(0, 9, (n, 1), device=device) + base).view(n, 1, 1, 32)
    x = padded[
        torch.arange(n, device=device).view(n, 1, 1, 1), torch.arange(3, device=device).view(1, 3, 1, 1), rows, cols
    ]
    angle = torch.rand(n, device=device) * (15 * math.pi / 180)
    theta = torch.zeros(n, 2, 3, device=device)
    theta[:, 0, 0] = torch.cos(angle)
    theta[:, 0, 1] = -torch.sin(angle)
    theta[:, 1, 0] = torch.sin(angle)
    theta[:, 1, 1] = torch.cos(angle)
    grid = F.affine_grid(theta, x.shape, align_corners=False)
    return F.grid_sample(x, grid, mode="nearest", padding_mode="zeros", align_corners=False)


@torch.no_grad()
def accuracy(net: Net, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> float:
    """Share of images whose highest available logit is the right class, with the network in evaluation mode."""
    was_training = net.training
    net.eval()
    hits = 0
    for i in range(0, len(x), 1000):
        with torch.autocast(x.device.type, enabled=x.device.type == "cuda"):
            logits = net(x[i : i + 1000]).float()
        hits += int(((logits + mask).argmax(1) == y[i : i + 1000]).sum())
    net.train(was_training)
    return hits / len(x)


def load_learner(path: str):
    """Import the file that defines `Learner` and return the class."""
    spec = importlib.util.spec_from_file_location("submitted_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def run_increment(learner_path: str, seed: int, out: Path, increment: int, epochs: int, data: str, device: str) -> dict:
    """Run one increment of the protocol and save its result.

    Reads `out/increment_{k-1}.pt` (none for the first increment), trains with the learner for `epochs`
    epochs on the classes available at this increment, and writes `out/increment_{k}.pt` (the
    best-validation weights) and `out/increment_{k}.json`.

    Args:
        learner_path: File defining `Learner`.
        seed: Decides the class order, the validation split and the random streams.
        out: Run directory; `out/state` is the learner's own directory.
        increment: 1 to INCREMENTS.
        epochs: Epochs of this increment.
        data: Training npz.
        device: "cuda" or "cpu".

    Returns:
        The row written to the json file: classes, validation accuracy, steps, seconds.
    """
    torch.manual_seed(seed * 1000 + increment)
    torch.backends.cudnn.benchmark = True
    order = class_order(seed)
    available = torch.from_numpy(order[: CLASSES_PER_INCREMENT * increment]).to(device)
    mask = torch.full((CLASSES,), -1e9, device=device)
    mask[available] = 0.0
    split = load_split(data, seed, device)
    keep = torch.isin(split["train_y"], available)
    x, y = split["train_x"][keep], split["train_y"][keep]
    keep = torch.isin(split["val_y"], available)
    val_x, val_y = split["val_x"][keep], split["val_y"][keep]

    net = Net().to(device).to(memory_format=torch.channels_last)
    if increment > 1:
        net.load_state_dict(torch.load(out / f"increment_{increment - 1}.pt", map_location=device, weights_only=True))

    state_dir = out / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    steps_per_epoch = len(x) // BATCH
    net.train()
    learner = load_learner(learner_path)(net, str(state_dir), device)
    learner.start_increment(increment, available.tolist(), epochs, steps_per_epoch)
    started, best, best_state = time.time(), -1.0, None
    for epoch in range(epochs):
        learner.start_epoch(epoch)
        net.train()
        perm = torch.randperm(len(x), device=device)
        for i in range(steps_per_epoch):
            idx = perm[i * BATCH : (i + 1) * BATCH]
            learner.update(augment(x[idx]).contiguous(memory_format=torch.channels_last), y[idx], mask)
        val = accuracy(net, val_x, val_y, mask)
        if val > best:
            best = val
            best_state = {k: v.detach().clone() for k, v in net.state_dict().items()}
    net.load_state_dict(best_state)
    learner.end_increment()
    torch.save(best_state, out / f"increment_{increment}.pt")
    row = {
        "increment": increment,
        "classes": len(available),
        "validation_accuracy": best,
        "steps": epochs * steps_per_epoch,
        "seconds": time.time() - started,
    }
    (out / f"increment_{increment}.json").write_text(json.dumps(row) + "\n")
    return row


def main() -> None:
    """Run all increments (or one, with --increment; or the first K, with --last) and print one line each."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner")
    ap.add_argument("seed", type=int)
    ap.add_argument("out", type=Path)
    ap.add_argument("--epochs", type=int, default=EPOCHS)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--increment", type=int, default=0)
    ap.add_argument("--last", type=int, default=INCREMENTS)
    args = ap.parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    args.out.mkdir(parents=True, exist_ok=True)
    todo = [args.increment] if args.increment else range(1, args.last + 1)
    for k in todo:
        row = run_increment(args.learner, args.seed, args.out, k, args.epochs, args.data, device)
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    sys.exit(main())
