"""Class-incremental CIFAR-10: the fixed protocol a learner is run through.

The protocol follows the class-incremental experiment of Dohare et al., "Loss of plasticity in
deep continual learning" (Nature 2024), on CIFAR-10 with a small network:

- Classes arrive two at a time: 2, 4, 6, 8 and then all 10, in an order drawn from the seed.
- At every increment the network is trained for EPOCHS epochs on all training images of all
  classes available so far (4,500 per class; 500 per class are held out for validation).
- Mini-batches of 90 images, each randomly flipped, shifted by up to 4 pixels and rotated by
  up to 15 degrees, after per-channel normalisation.
- When two classes arrive, their two output units are re-initialised.
- After every epoch the network is evaluated on the validation images of the available
  classes. The weights with the best validation accuracy of the increment are the result of
  that increment: they are saved, and the next increment starts from them.

What a learner decides is how the weights change: `Learner.update` receives each mini-batch and
must change the network's parameters in place. Everything else above is fixed.

The learner object is rebuilt at the start of every increment (each increment may run in its
own process). Anything it wants to carry over belongs in the directory it is given.

usage: python protocol.py LEARNER.py SEED OUT_DIR [--epochs N] [--data PATH] [--increment K]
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

CLASSES_PER_INCREMENT = 2
INCREMENTS = 5
EPOCHS = 200
BATCH = 90
VALIDATION_PER_CLASS = 500
DATA = "/app/data/cifar10_train.npz"
MEAN = (0.4914, 0.4822, 0.4465)
STD = (0.2470, 0.2435, 0.2616)


class Net(nn.Module):
    """The fixed network: three convolutions, a global average pool and two dense layers."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = nn.Conv2d(3, 16, 5, padding=2)
        self.conv2 = nn.Conv2d(16, 32, 5, padding=2)
        self.conv3 = nn.Conv2d(32, 64, 3, padding=1)
        self.fc1 = nn.Linear(64, 64)
        self.fc2 = nn.Linear(64, 10)
        for layer in self.hidden_layers() + [self.fc2]:
            init_layer(layer)

    def hidden_layers(self) -> list[nn.Module]:
        """The four layers with hidden units (16, 32, 64 and 64 of them), in order."""
        return [self.conv1, self.conv2, self.conv3, self.fc1]

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Logits [N, 10] for normalised images [N, 3, 32, 32].

        The four hidden activations of the pass are kept in `self.activations` (after ReLU;
        the convolutional ones before pooling) for learners that want them.
        """
        h1 = F.relu(self.conv1(x))
        h2 = F.relu(self.conv2(F.max_pool2d(h1, 2)))
        h3 = F.relu(self.conv3(F.max_pool2d(h2, 2)))
        h4 = F.relu(self.fc1(h3.mean(dim=(2, 3))))
        self.activations = [h1, h2, h3, h4]
        return self.fc2(h4)


def init_layer(layer: nn.Module) -> None:
    """Initial distribution of every layer: Kaiming-normal weights and zero biases."""
    nn.init.kaiming_normal_(layer.weight, nonlinearity="relu")
    nn.init.zeros_(layer.bias)


def class_order(seed: int) -> np.ndarray:
    """The order in which the ten classes arrive for a seed."""
    return np.random.default_rng(seed).permutation(10)


def load_split(data: str, seed: int, device: str) -> dict[str, torch.Tensor]:
    """Load the training file and split it into training and validation images for a seed.

    Args:
        data: npz with `images` uint8 [N, 32, 32, 3] and `labels` int64 [N]. It may hold
            only some of the classes; the split of a class does not depend on the others.
        seed: Decides which 500 images of each class are held out for validation.
        device: Where the tensors are placed.

    Returns:
        Normalised image tensors [N, 3, 32, 32] and label tensors under the keys
        train_x, train_y, val_x, val_y.
    """
    d = np.load(data)
    images, labels = d["images"], d["labels"]
    held = np.zeros(len(labels), dtype=bool)
    for c in np.unique(labels):
        members = np.flatnonzero(labels == c)
        rng = np.random.default_rng([seed, int(c)])
        held[rng.choice(members, VALIDATION_PER_CLASS, replace=False)] = True
    mean = torch.tensor(MEAN, device=device).view(1, 3, 1, 1)
    std = torch.tensor(STD, device=device).view(1, 3, 1, 1)

    def prep(a: np.ndarray) -> torch.Tensor:
        return (
            (torch.from_numpy(a).to(device).permute(0, 3, 1, 2).float() / 255) - mean
        ) / std

    def lab(a: np.ndarray) -> torch.Tensor:
        return torch.from_numpy(a).to(device).long()

    return {
        "train_x": prep(images[~held]),
        "train_y": lab(labels[~held]),
        "val_x": prep(images[held]),
        "val_y": lab(labels[held]),
    }


def augment(x: torch.Tensor) -> torch.Tensor:
    """Random horizontal flip, shift of up to 4 pixels and rotation of up to 15 degrees."""
    n, device = len(x), x.device
    flip = torch.where(torch.rand(n, device=device) < 0.5, -1.0, 1.0)
    angle = (torch.rand(n, device=device) * 2 - 1) * (15 * math.pi / 180)
    theta = torch.zeros(n, 2, 3, device=device)
    theta[:, 0, 0] = torch.cos(angle) * flip
    theta[:, 0, 1] = -torch.sin(angle)
    theta[:, 0, 2] = torch.randint(-4, 5, (n,), device=device).float() / 16
    theta[:, 1, 0] = torch.sin(angle) * flip
    theta[:, 1, 1] = torch.cos(angle)
    theta[:, 1, 2] = torch.randint(-4, 5, (n,), device=device).float() / 16
    grid = F.affine_grid(theta, x.shape, align_corners=False)
    return F.grid_sample(x, grid, padding_mode="zeros", align_corners=False)


@torch.no_grad()
def accuracy(net: Net, x: torch.Tensor, y: torch.Tensor, mask: torch.Tensor) -> float:
    """Share of images whose highest available logit is the right class."""
    hits = 0
    for i in range(0, len(x), 2000):
        hits += int(((net(x[i : i + 2000]) + mask).argmax(1) == y[i : i + 2000]).sum())
    return hits / len(x)


def load_learner(path: str):
    """Import the file that defines `Learner` and return the class."""
    spec = importlib.util.spec_from_file_location("submitted_learner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Learner


def run_increment(
    learner_path: str,
    seed: int,
    out: Path,
    increment: int,
    epochs: int,
    data: str,
    device: str,
) -> dict:
    """Run one increment of the protocol and save its result.

    Reads `out/increment_{k-1}.pt` (none for the first increment), trains with the learner for
    `epochs` epochs on the classes available at this increment, and writes
    `out/increment_{k}.pt` (the best-validation weights) and `out/increment_{k}.json`.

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
    order = class_order(seed)
    available = torch.from_numpy(order[: CLASSES_PER_INCREMENT * increment]).to(device)
    arriving = torch.from_numpy(
        order[
            CLASSES_PER_INCREMENT * (increment - 1) : CLASSES_PER_INCREMENT * increment
        ]
    ).to(device)
    mask = torch.full((10,), -1e9, device=device)
    mask[available] = 0.0
    split = load_split(data, seed, device)
    keep = torch.isin(split["train_y"], available)
    x, y = split["train_x"][keep], split["train_y"][keep]
    keep = torch.isin(split["val_y"], available)
    val_x, val_y = split["val_x"][keep], split["val_y"][keep]

    net = Net().to(device)
    previous = out / f"increment_{increment - 1}.pt"
    if increment > 1:
        net.load_state_dict(
            torch.load(previous, map_location=device, weights_only=True)
        )
    with torch.no_grad():
        fresh = torch.empty(CLASSES_PER_INCREMENT, 64, device=device)
        nn.init.kaiming_normal_(fresh, nonlinearity="relu")
        net.fc2.weight[arriving] = fresh
        net.fc2.bias[arriving] = 0.0

    state_dir = out / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    steps_per_epoch = len(x) // BATCH
    learner = load_learner(learner_path)(net, str(state_dir), device)
    learner.start_increment(increment, available.tolist(), epochs, steps_per_epoch)
    started, best, best_state = time.time(), -1.0, None
    for epoch in range(epochs):
        learner.start_epoch(epoch)
        perm = torch.randperm(len(x), device=device)
        for i in range(steps_per_epoch):
            idx = perm[i * BATCH : (i + 1) * BATCH]
            learner.update(augment(x[idx]), y[idx], mask)
        val = accuracy(net, val_x, val_y, mask)
        if val > best:
            best = val
            best_state = {k: v.detach().clone() for k, v in net.state_dict().items()}
    net.load_state_dict(best_state)
    learner.end_increment()
    torch.save(best_state, out / f"increment_{increment}.pt")
    row = {
        "increment": increment,
        "classes": available.tolist(),
        "validation_accuracy": best,
        "steps": epochs * steps_per_epoch,
        "seconds": time.time() - started,
    }
    (out / f"increment_{increment}.json").write_text(json.dumps(row) + "\n")
    return row


def main() -> None:
    """Run all increments (or one, with --increment) and print one line per increment."""
    ap = argparse.ArgumentParser()
    ap.add_argument("learner")
    ap.add_argument("seed", type=int)
    ap.add_argument("out", type=Path)
    ap.add_argument("--epochs", type=int, default=EPOCHS)
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--increment", type=int, default=0)
    args = ap.parse_args()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    args.out.mkdir(parents=True, exist_ok=True)
    todo = [args.increment] if args.increment else range(1, INCREMENTS + 1)
    for k in todo:
        row = run_increment(
            args.learner, args.seed, args.out, k, args.epochs, args.data, device
        )
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    sys.exit(main())
