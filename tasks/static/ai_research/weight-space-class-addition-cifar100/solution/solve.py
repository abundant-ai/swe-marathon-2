"""Reference solution: ten weight files, each computed from the previous file and one increment's images.

Increment 1 trains the starting network on its ten classes. Every later increment trains a copy of the
previous network on the ten new classes only, with cross-entropy over the ten new logits and a distillation
term that keeps the logits of the earlier classes close to the previous network's on the same images (Li and
Hoiem, "Learning without Forgetting"). Afterwards the new rows of the last layer are rescaled so that their
mean norm equals that of the earlier rows (Zhao et al., "Maintaining Discrimination and Fairness in Class
Incremental Learning"). No image of an earlier increment is read, and nothing but the previous weight file is
carried over.

usage: python solve.py [INPUTS=/app/inputs] [OUT=/app/submission]   (EPOCHS from the environment)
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
sys.path.insert(0, str(INPUTS))
from model import Net, float_state

EPOCHS = int(os.environ.get("EPOCHS", "60"))
BATCH, LR, WD, TEMP = 128, 0.1, 5e-4, 2.0
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
AMP = DEVICE == "cuda"


def augment(x: torch.Tensor) -> torch.Tensor:
    """Random horizontal flip per image and one random 4-pixel shift per batch."""
    flip = torch.rand(x.shape[0], device=x.device) < 0.5
    x = torch.where(flip[:, None, None, None], x.flip(3), x)
    i, j = torch.randint(0, 9, (2,)).tolist()
    return F.pad(x, (4, 4, 4, 4), mode="reflect")[:, :, i : i + 32, j : j + 32]


def train(net: Net, x: torch.Tensor, y: torch.Tensor, loss_fn) -> None:
    """SGD with Nesterov momentum and a one-cycle learning rate for EPOCHS passes over (x, y).

    Args:
        net: Network to train in place.
        x: Images, float in [0, 1], [N, 3, 32, 32], on DEVICE.
        y: Class indices, [N], on DEVICE.
        loss_fn: Maps (network, image batch, label batch) to a scalar loss.
    """
    opt = torch.optim.SGD(net.parameters(), lr=LR, momentum=0.9, weight_decay=WD, nesterov=True)
    steps = EPOCHS * ((len(x) + BATCH - 1) // BATCH)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=LR, total_steps=steps)
    scaler = torch.amp.GradScaler(enabled=AMP)
    net.train()
    for _ in range(EPOCHS):
        perm = torch.randperm(len(x), device=x.device)
        for i in range(0, len(x), BATCH):
            idx = perm[i : i + BATCH]
            if len(idx) < 2:
                sched.step()
                continue
            with torch.autocast(DEVICE, enabled=AMP):
                loss = loss_fn(net, augment(x[idx]), y[idx])
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()


def mask_for(classes: list[int]) -> torch.Tensor:
    """Additive logit mask that leaves only the given classes in the softmax."""
    mask = torch.full((100,), -1e4, device=DEVICE)
    mask[classes] = 0.0
    return mask


def step(net: Net, x: torch.Tensor, y: torch.Tensor, old: list[int], new: list[int]) -> None:
    """One increment: update the network in place from the new classes' images only.

    Args:
        net: The previous increment's network (the starting network at increment 1).
        x: Images of the new classes.
        y: Their labels.
        old: Classes of earlier increments (empty at increment 1).
        new: The classes arriving now.
    """
    new_mask = mask_for(new)
    if not old:
        train(net, x, y, lambda n, xb, yb: F.cross_entropy(n(xb).float() + new_mask, yb))
        return
    teacher = copy.deepcopy(net).eval()
    old_index = torch.tensor(old, device=DEVICE)
    with torch.no_grad():
        net.fc.weight[new] = 0.0
        net.fc.bias[new] = 0.0
    weight = len(old) / len(new)

    def loss_fn(n: Net, xb: torch.Tensor, yb: torch.Tensor) -> torch.Tensor:
        z = n(xb).float()
        with torch.no_grad():
            zt = teacher(xb).float()[:, old_index]
        kd = F.kl_div(F.log_softmax(z[:, old_index] / TEMP, 1), F.softmax(zt / TEMP, 1), reduction="batchmean")
        return F.cross_entropy(z + new_mask, yb) + weight * TEMP * TEMP * kd

    train(net, x, y, loss_fn)
    with torch.no_grad():
        w = net.fc.weight
        gain = w[old].norm(dim=1).mean() / w[new].norm(dim=1).mean()
        w[new] *= gain
        net.fc.bias[new] *= gain


def main() -> None:
    """Write model_1.safetensors to model_10.safetensors, each from the one before."""
    torch.manual_seed(0)
    spec = json.loads((INPUTS / "spec.json").read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    previous = INPUTS / "start.safetensors"
    old: list[int] = []
    for entry in spec["increments"]:
        k = entry["increment"]
        net = Net().to(DEVICE)
        net.load_state_dict(load_file(str(previous)), strict=True)
        data = np.load(INPUTS / f"increment_{k}.npz")
        x = torch.from_numpy(data["images"]).to(DEVICE).float() / 255
        y = torch.from_numpy(data["labels"].astype(np.int64)).to(DEVICE)
        new = [int(c) for c in entry["new_classes"]]
        step(net, x, y, old, new)
        previous = OUT / f"model_{k}.safetensors"
        save_file(float_state(net), str(previous))
        old += new
        print(f"increment {k}: wrote {previous}", flush=True)


if __name__ == "__main__":
    main()
