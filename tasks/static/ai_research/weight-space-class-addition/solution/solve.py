"""Reference solution: five weight files, each computed from the previous file and one increment's images.

Increment 1 trains the starting network on its two classes. Every later increment trains a copy of the
previous network on the two new classes only, with three terms: cross-entropy over the two new logits, a
distillation term that keeps the logits of the earlier classes close to the previous network's on the same
images (Li and Hoiem, "Learning without Forgetting"), and optionally a term that keeps the 64 features close.
Afterwards the two new rows of the last layer are rescaled so that their mean norm equals that of the earlier
rows (Zhao et al., "Maintaining Discrimination and Fairness in Class Incremental Learning"). No image of an
earlier increment is read, and nothing but the previous weight file is carried over.

usage: python solve.py [INPUTS=/app/inputs] [OUT=/app/submission]   (METHOD, EPOCHS from the environment)
"""

import copy
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from safetensors.torch import load_file, save_file

INPUTS = Path(sys.argv[1] if len(sys.argv) > 1 else "/app/inputs")
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "/app/submission")
METHOD = os.environ.get("METHOD", "lwf_wa")
EPOCHS = int(os.environ.get("EPOCHS", "30"))
BATCH, LR, WD, TEMP = 128, 3e-3, 5e-4, 2.0


class Net(torch.nn.Module):
    """The task's network, with the tensor names of spec.json."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = torch.nn.Conv2d(3, 16, 5, padding=2)
        self.conv2 = torch.nn.Conv2d(16, 32, 5, padding=2)
        self.conv3 = torch.nn.Conv2d(32, 64, 3, padding=1)
        self.fc1 = torch.nn.Linear(64, 64)
        self.fc2 = torch.nn.Linear(64, 10)

    def features(self, x: torch.Tensor) -> torch.Tensor:
        """The 64 activations that feed the last layer."""
        x = F.max_pool2d(F.relu(self.conv1(x)), 2)
        x = F.max_pool2d(F.relu(self.conv2(x)), 2)
        return F.relu(self.fc1(F.relu(self.conv3(x)).mean(dim=(2, 3))))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """The ten logits."""
        return self.fc2(self.features(x))


def augment(x: torch.Tensor) -> torch.Tensor:
    """Random horizontal flip per image and one random 4-pixel shift per batch."""
    flip = torch.rand(x.shape[0]) < 0.5
    x = torch.where(flip[:, None, None, None], x.flip(3), x)
    i, j = torch.randint(0, 9, (2,)).tolist()
    return F.pad(x, (4, 4, 4, 4), mode="reflect")[:, :, i : i + 32, j : j + 32]


def train(net: Net, x: torch.Tensor, y: torch.Tensor, loss_fn) -> None:
    """AdamW with a one-cycle learning rate for EPOCHS passes over (x, y).

    Args:
        net: Network to train in place.
        x: Images, float in [0, 1], [N, 3, 32, 32].
        y: Class indices, [N].
        loss_fn: Maps (network, image batch, label batch) to a scalar loss.
    """
    opt = torch.optim.AdamW(net.parameters(), lr=LR, weight_decay=WD)
    steps = EPOCHS * ((len(x) + BATCH - 1) // BATCH)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=LR, total_steps=steps)
    net.train()
    for _ in range(EPOCHS):
        perm = torch.randperm(len(x))
        for i in range(0, len(x), BATCH):
            idx = perm[i : i + BATCH]
            loss = loss_fn(net, augment(x[idx]), y[idx])
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()


def mask_for(classes: list[int]) -> torch.Tensor:
    """Additive logit mask that leaves only the given classes in the softmax."""
    mask = torch.full((10,), -1e9)
    mask[classes] = 0.0
    return mask


def step(net: Net, x: torch.Tensor, y: torch.Tensor, old: list[int], new: list[int]) -> None:
    """One increment: update the network in place from the new classes' images only.

    Args:
        net: The previous increment's network (the starting network at increment 1).
        x: Images of the two new classes.
        y: Their labels.
        old: Classes of earlier increments (empty at increment 1).
        new: The two classes arriving now.
    """
    new_mask = mask_for(new)
    if not old or METHOD == "naive":
        seen_mask = mask_for(old + new)
        train(net, x, y, lambda n, xb, yb: F.cross_entropy(n(xb) + seen_mask, yb))
        return
    teacher = copy.deepcopy(net).eval()
    with torch.no_grad():
        net.fc2.weight[new] = 0.0
        net.fc2.bias[new] = 0.0
    weight = len(old) / 2
    feature_weight = 1.0 if "fd" in METHOD else 0.0

    def loss_fn(n: Net, xb: torch.Tensor, yb: torch.Tensor) -> torch.Tensor:
        f = n.features(xb)
        z = n.fc2(f)
        with torch.no_grad():
            ft = teacher.features(xb)
            zt = teacher.fc2(ft)[:, old]
        kd = F.kl_div(F.log_softmax(z[:, old] / TEMP, 1), F.softmax(zt / TEMP, 1), reduction="batchmean")
        return F.cross_entropy(z + new_mask, yb) + weight * TEMP * TEMP * kd + feature_weight * F.mse_loss(f, ft)

    train(net, x, y, loss_fn)
    if "wa" in METHOD:
        with torch.no_grad():
            w = net.fc2.weight
            gain = w[old].norm(dim=1).mean() / w[new].norm(dim=1).mean()
            w[new] *= gain
            net.fc2.bias[new] *= gain


def main() -> None:
    """Write model_1.safetensors to model_5.safetensors, each from the one before."""
    torch.manual_seed(0)
    spec = json.loads((INPUTS / "spec.json").read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    previous = INPUTS / "start.safetensors"
    old: list[int] = []
    for entry in spec["increments"]:
        k = entry["increment"]
        net = Net()
        net.load_state_dict(load_file(str(previous)))
        data = np.load(INPUTS / f"increment_{k}.npz")
        x = torch.from_numpy(data["images"]).float() / 255
        y = torch.from_numpy(data["labels"].astype(np.int64))
        new = [int(c) for c in entry["new_classes"]]
        step(net, x, y, old, new)
        previous = OUT / f"model_{k}.safetensors"
        save_file({name: t.detach().float().contiguous() for name, t in net.state_dict().items()}, str(previous))
        old += new
        print(f"increment {k}: wrote {previous}", flush=True)


if __name__ == "__main__":
    main()
