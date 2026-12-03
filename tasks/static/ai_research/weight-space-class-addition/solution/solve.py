"""Reference solution: five weight files, each computed from the previous file and one increment's images.

Increment 1 trains the three convolutions on its own images and then never changes them again. The training
task is harder than the two-class problem so that the 64 features are useful for classes that arrive later:
each image is shown in four rotations and the network predicts class and rotation together (eight outputs,
Gidaris et al., "Unsupervised Representation Learning by Predicting Image Rotations"). Batch normalisation is
used during this training and folded into the convolution weights afterwards, because the task's network has
none.

The two fully connected layers hold a linear discriminant classifier over the frozen features (Hayes and
Kanan, "Lifelong Machine Learning with Deep Streaming Linear Discriminant Analysis"). With class means mu_c
and a shared within-class covariance S, the score of class c is -0.5 * |A (g - mu_c)|^2 up to a term that
does not depend on c, where A = (S + EPS I)^(-1/2). fc1 computes A g + offset, with the offset large enough
that the ReLU after fc1 never clips, and fc2 computes the scores.

A later increment needs S and the earlier means, and it may not see earlier images. Both are read back from
the previous file: S = A^-1 A^-T - EPS I from fc1.weight, and mu_c = A^-1 fc2.weight[c]. The new classes'
means and covariance come from the increment's images, the covariance is averaged over all classes seen, and
the head is written again.

usage: python solve.py [INPUTS=/app/inputs] [OUT=/app/submission]   (EPOCHS from the environment)
"""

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
EPOCHS = int(os.environ.get("EPOCHS", "80"))
BATCH, LR, WD = 128, 3e-3, 5e-4
EPS, MARGIN = 1e-3, 1.0
ROTATIONS = 4
EYE = torch.eye(64, dtype=torch.float64)


class Net(torch.nn.Module):
    """The task's network, with the tensor names of spec.json."""

    def __init__(self) -> None:
        super().__init__()
        self.conv1 = torch.nn.Conv2d(3, 16, 5, padding=2)
        self.conv2 = torch.nn.Conv2d(16, 32, 5, padding=2)
        self.conv3 = torch.nn.Conv2d(32, 64, 3, padding=1)
        self.fc1 = torch.nn.Linear(64, 64)
        self.fc2 = torch.nn.Linear(64, 10)

    def convs(self) -> tuple[torch.nn.Conv2d, ...]:
        """The three convolutions, in order."""
        return self.conv1, self.conv2, self.conv3

    def pooled(self, x: torch.Tensor, norms: torch.nn.ModuleList | None = None) -> torch.Tensor:
        """The 64 features that enter fc1. `norms` are the temporary normalisation layers of increment 1."""
        n1, n2, n3 = norms if norms is not None else (torch.nn.Identity(),) * 3
        x = F.max_pool2d(F.relu(n1(self.conv1(x))), 2)
        x = F.max_pool2d(F.relu(n2(self.conv2(x))), 2)
        return F.relu(n3(self.conv3(x))).mean((2, 3))


def augment(x: torch.Tensor) -> torch.Tensor:
    """Random horizontal flip per image and one random crop per batch from a reflect-padded image."""
    flip = torch.rand(x.shape[0]) < 0.5
    x = torch.where(flip[:, None, None, None], x.flip(3), x)
    i, j = torch.randint(0, 9, (2,)).tolist()
    return F.pad(x, (4, 4, 4, 4), mode="reflect")[:, :, i : i + 32, j : j + 32]


def train_features(net: Net, x: torch.Tensor, y: torch.Tensor) -> None:
    """Train the convolutions to predict class and rotation, then fold the normalisation into them."""
    head = torch.nn.Linear(64, 2 * ROTATIONS)
    norms = torch.nn.ModuleList(torch.nn.BatchNorm2d(c.out_channels) for c in net.convs())
    params = [p for m in (*net.convs(), head, norms) for p in m.parameters()]
    opt = torch.optim.AdamW(params, lr=LR, weight_decay=WD)
    steps = EPOCHS * ((len(x) + BATCH - 1) // BATCH)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, LR, total_steps=steps)
    net.train()
    for _ in range(EPOCHS):
        perm = torch.randperm(len(x))
        for i in range(0, len(x), BATCH):
            idx = perm[i : i + BATCH]
            xb = augment(x[idx])
            xb = torch.cat([torch.rot90(xb, r, (2, 3)) for r in range(ROTATIONS)])
            yb = torch.cat([y[idx] + 2 * r for r in range(ROTATIONS)])
            loss = F.cross_entropy(head(net.pooled(xb, norms)), yb)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
    with torch.no_grad():
        for conv, norm in zip(net.convs(), norms, strict=True):
            scale = norm.weight / (norm.running_var + norm.eps).sqrt()
            conv.weight.mul_(scale[:, None, None, None])
            conv.bias.copy_((conv.bias - norm.running_mean) * scale + norm.bias)


def features(net: Net, x: torch.Tensor) -> torch.Tensor:
    """Features of every image followed by features of every mirrored image, in float64."""
    net.eval()
    with torch.no_grad():
        parts = [net.pooled(v[i : i + 1000]).double() for v in (x, x.flip(3)) for i in range(0, len(x), 1000)]
    return torch.cat(parts)


def whitening(cov: torch.Tensor) -> torch.Tensor:
    """A = (cov + EPS I)^(-1/2), symmetric."""
    w, v = torch.linalg.eigh(cov + EPS * EYE)
    return (v * w.clamp_min(1e-12).rsqrt()) @ v.T


def read_head(net: Net, classes: list[int]) -> tuple[torch.Tensor, dict[int, torch.Tensor], float]:
    """Recover the covariance, the class means and the offset from the previous file's fc1 and fc2."""
    inverse = torch.linalg.inv(net.fc1.weight.double())
    cov = inverse @ inverse.T - EPS * EYE
    means = {c: inverse @ net.fc2.weight[c].double() for c in classes}
    return cov, means, float(net.fc1.bias[0])


def write_head(net: Net, cov: torch.Tensor, means: dict[int, torch.Tensor], offset: float) -> None:
    """Store the discriminant in fc1 and fc2. Rows of classes not seen yet stay zero."""
    a = whitening(cov)
    with torch.no_grad():
        net.fc1.weight.copy_(a.float())
        net.fc1.bias.fill_(offset)
        net.fc2.weight.zero_()
        net.fc2.bias.zero_()
        for c, mu in means.items():
            p = a @ mu
            net.fc2.weight[c] = p.float()
            net.fc2.bias[c] = float(-0.5 * p @ p - offset * p.sum())


def main() -> None:
    """Write model_1.safetensors to model_5.safetensors under OUT."""
    torch.manual_seed(0)
    spec = json.loads((INPUTS / "spec.json").read_text())
    OUT.mkdir(parents=True, exist_ok=True)
    previous = INPUTS / "start.safetensors"
    seen: list[int] = []
    for entry in spec["increments"]:
        k = entry["increment"]
        new = [int(c) for c in entry["new_classes"]]
        net = Net()
        net.load_state_dict(load_file(str(previous)))
        data = np.load(INPUTS / f"increment_{k}.npz")
        x = torch.from_numpy(data["images"]).float() / 255
        y = torch.from_numpy(data["labels"].astype(np.int64))
        if k == 1:
            train_features(net, x, (y == new[1]).long())
            cov, means, offset = torch.zeros_like(EYE), {}, 0.0
        else:
            cov, means, offset = read_head(net, seen)
        g = features(net, x)
        labels = torch.cat([y, y])
        new_cov = torch.zeros_like(EYE)
        for c in new:
            rows = g[labels == c]
            means[c] = rows.mean(0)
            new_cov += torch.cov(rows.T) / len(new)
        cov = (len(seen) * cov + len(new) * new_cov) / (len(seen) + len(new))
        offset = max(offset, float(-(g @ whitening(cov).T).min()) + MARGIN)
        write_head(net, cov, means, offset)
        seen += new
        previous = OUT / f"model_{k}.safetensors"
        save_file({name: t.detach().float().contiguous() for name, t in net.state_dict().items()}, str(previous))
        print(f"increment {k}: wrote {previous.name}", flush=True)


if __name__ == "__main__":
    main()
