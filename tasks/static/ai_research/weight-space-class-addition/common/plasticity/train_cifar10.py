"""Class-incremental CIFAR-10 with a small CNN, following the protocol of Dohare et al.,
"Loss of plasticity in deep continual learning" (Nature 2024), scaled from CIFAR-100/ResNet-18.

Protocol: classes arrive two at a time (2, 4, 6, 8, 10) in a random order; at each increment
the network is trained for EPOCHS epochs on all data of all classes available so far (4,500
training images per class, 500 validation, 1,000 test); the learning rate is LR for the first
30% of an increment's epochs, then LR/5, LR/25 (from 60%) and LR/125 (from 80%), as in the
paper's 0.1 / 0.02 / 0.004 / 0.0008 at epochs 0 / 60 / 120 / 160 of 200, and resets at each
increment; SGD with momentum 0.9, weight decay 5e-4, mini-batches of 90; random horizontal
flip, 4-pixel shift and rotation within 15 degrees; per-channel normalisation; the network
with the best validation accuracy of an increment is the one tested and the one the next
increment starts from; two new output units are initialised when their classes arrive.

Network: conv5x5(3->16) relu maxpool2, conv5x5(16->32) relu maxpool2, conv3x3(32->64) relu,
global average pool, fc 64->64 relu, fc 64->10 (37,354 weights, no normalisation layers).

Algorithms: "base"; "cbp" (base plus continual backpropagation on the 16, 32, 64 and 64 hidden
units: replacement rate RATE, maturity threshold 1,000 updates, contribution utility with
decay 0.99); "sp" (base plus Gaussian weight noise of standard deviation 1e-5 each step);
"scratch" (base, re-initialised at the start of every increment: the reference).

usage: python train.py ALGO SEED OUT_JSON EPOCHS LR [RATE]
"""

import json, math, sys, time
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F

ALGO, SEED, OUT, EPOCHS, LR = (
    sys.argv[1],
    int(sys.argv[2]),
    sys.argv[3],
    int(sys.argv[4]),
    float(sys.argv[5]),
)
RATE = float(sys.argv[6]) if len(sys.argv) > 6 else 1e-5
BATCH, WD, MOM, MATURITY, DECAY, NOISE, STEP, INCREMENTS = (
    90,
    5e-4,
    0.9,
    1000,
    0.99,
    1e-5,
    2,
    5,
)
torch.manual_seed(SEED)
rng = np.random.default_rng(SEED)
torch.set_num_threads(1)
dev = "cuda" if torch.cuda.is_available() else "cpu"


class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.conv1 = nn.Conv2d(3, 16, 5, padding=2)
        self.conv2 = nn.Conv2d(16, 32, 5, padding=2)
        self.conv3 = nn.Conv2d(32, 64, 3, padding=1)
        self.fc1 = nn.Linear(64, 64)
        self.fc2 = nn.Linear(64, 10)
        self.layers = [self.conv1, self.conv2, self.conv3, self.fc1, self.fc2]
        self.reset()

    def reset(self):
        for m in self.layers:
            nn.init.kaiming_normal_(m.weight, nonlinearity="relu")
            nn.init.zeros_(m.bias)

    def forward(self, x):
        h1 = F.relu(self.conv1(x))
        h2 = F.relu(self.conv2(F.max_pool2d(h1, 2)))
        h3 = F.relu(self.conv3(F.max_pool2d(h2, 2)))
        h4 = F.relu(self.fc1(h3.mean(dim=(2, 3))))
        self.acts = [h1, h2, h3, h4]
        return self.fc2(h4)


class CBP:
    def __init__(self, net):
        self.net = net
        n = [16, 32, 64, 64]
        self.util = [torch.zeros(k, device=dev) for k in n]
        self.age = [torch.zeros(k, device=dev) for k in n]
        self.acc = [0.0] * 4
        self.replaced = 0

    @torch.no_grad()
    def step(self, opt):
        L = self.net.layers
        for i in range(4):
            h = self.net.acts[i]
            act = h.abs().mean(dim=(0, 2, 3)) if h.dim() == 4 else h.abs().mean(dim=0)
            nxt = L[i + 1].weight
            out_w = (
                nxt.abs().sum(dim=(0, 2, 3)) if nxt.dim() == 4 else nxt.abs().sum(dim=0)
            )
            self.age[i] += 1
            self.util[i].mul_(DECAY).add_((1 - DECAY) * act * out_w)
            eligible = self.age[i] > MATURITY
            self.acc[i] += RATE * int(eligible.sum())
            while self.acc[i] >= 1.0 and bool(eligible.any()):
                self.acc[i] -= 1.0
                u = torch.where(
                    eligible,
                    self.util[i] / (1 - DECAY ** self.age[i]),
                    torch.full_like(self.util[i], float("inf")),
                )
                r = int(u.argmin())
                fresh = torch.empty_like(L[i].weight[r : r + 1])
                nn.init.kaiming_normal_(fresh, nonlinearity="relu")
                L[i].weight[r] = fresh[0]
                L[i].bias[r] = 0.0
                nxt[:, r] = 0.0
                for p, idx in (
                    (L[i].weight, (r,)),
                    (L[i].bias, (r,)),
                    (nxt, (slice(None), r)),
                ):
                    buf = opt.state.get(p, {}).get("momentum_buffer")
                    if buf is not None:
                        buf[idx] = 0.0
                self.util[i][r] = 0.0
                self.age[i][r] = 0.0
                eligible[r] = False
                self.replaced += 1


d = np.load("/app/data/cifar10.npz")
xtr, ytr, xte, yte = (
    d["train_images"],
    d["train_labels"],
    d["test_images"],
    d["test_labels"],
)
order = rng.permutation(10)
val_mask = np.zeros(len(ytr), dtype=bool)
for c in range(10):
    val_mask[rng.choice(np.flatnonzero(ytr == c), 500, replace=False)] = True
mean = (
    torch.tensor(xtr.reshape(-1, 3).mean(0) / 255, device=dev).view(1, 3, 1, 1).float()
)
std = torch.tensor(xtr.reshape(-1, 3).std(0) / 255, device=dev).view(1, 3, 1, 1).float()
prep = lambda a: (
    ((torch.from_numpy(a).to(dev).permute(0, 3, 1, 2).float() / 255) - mean) / std
)
lab = lambda a: torch.from_numpy(a).to(dev).long()
Xtr, Ytr, Xva, Yva, Xte, Yte = (
    prep(xtr[~val_mask]),
    lab(ytr[~val_mask]),
    prep(xtr[val_mask]),
    lab(ytr[val_mask]),
    prep(xte),
    lab(yte),
)


def augment(x):
    n = len(x)
    flip = torch.where(torch.rand(n, device=dev) < 0.5, -1.0, 1.0)
    ang = (torch.rand(n, device=dev) * 2 - 1) * (15 * math.pi / 180)
    theta = torch.zeros(n, 2, 3, device=dev)
    theta[:, 0, 0] = torch.cos(ang) * flip
    theta[:, 0, 1] = -torch.sin(ang)
    theta[:, 0, 2] = torch.randint(-4, 5, (n,), device=dev).float() / 16
    theta[:, 1, 0] = torch.sin(ang) * flip
    theta[:, 1, 1] = torch.cos(ang)
    theta[:, 1, 2] = torch.randint(-4, 5, (n,), device=dev).float() / 16
    return F.grid_sample(
        x,
        F.affine_grid(theta, x.shape, align_corners=False),
        padding_mode="zeros",
        align_corners=False,
    )


@torch.no_grad()
def accuracy(net, X, Y, classes, mask):
    sel = torch.isin(Y, classes)
    X, Y = X[sel], Y[sel]
    return sum(
        int(((net(X[i : i + 2000]) + mask).argmax(1) == Y[i : i + 2000]).sum())
        for i in range(0, len(X), 2000)
    ) / len(X)


net = Net().to(dev)
net.layers = [net.conv1, net.conv2, net.conv3, net.fc1, net.fc2]
cbp = CBP(net) if ALGO == "cbp" else None
results = {
    "device": dev,
    "algo": ALGO,
    "seed": SEED,
    "epochs": EPOCHS,
    "lr": LR,
    "rate": RATE,
    "class_order": order.tolist(),
    "increments": [],
}
t0 = time.time()
steps = 0
for inc in range(1, INCREMENTS + 1):
    classes = torch.from_numpy(order[: STEP * inc]).to(dev)
    mask = torch.full((10,), -1e9, device=dev)
    mask[classes] = 0.0
    if ALGO == "scratch":
        net.reset()
    with torch.no_grad():
        new = torch.from_numpy(order[STEP * (inc - 1) : STEP * inc]).to(dev)
        fresh = torch.empty(STEP, 64, device=dev)
        nn.init.kaiming_normal_(fresh, nonlinearity="relu")
        net.fc2.weight[new] = fresh
        net.fc2.bias[new] = 0.0
    opt = torch.optim.SGD(net.parameters(), lr=LR, momentum=MOM, weight_decay=WD)
    sel = torch.isin(Ytr, classes)
    X, Y = Xtr[sel], Ytr[sel]
    best = (-1.0, None)
    diverged = False
    for ep in range(EPOCHS):
        frac = ep / EPOCHS
        lr = LR * (
            1 if frac < 0.3 else 0.2 if frac < 0.6 else 0.04 if frac < 0.8 else 0.008
        )
        for g in opt.param_groups:
            g["lr"] = lr
        perm = torch.randperm(len(X), device=dev)
        for i in range(0, len(X) - BATCH + 1, BATCH):
            idx = perm[i : i + BATCH]
            loss = F.cross_entropy(net(augment(X[idx])) + mask, Y[idx])
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            steps += 1
            if ALGO == "sp":
                with torch.no_grad():
                    for p in net.parameters():
                        p.add_(torch.randn_like(p) * NOISE)
            if cbp:
                cbp.step(opt)
        if not math.isfinite(float(loss)):
            diverged = True
            break
        va = accuracy(net, Xva, Yva, classes, mask)
        if va > best[0]:
            best = (va, {k: v.detach().clone() for k, v in net.state_dict().items()})
    if best[1] is not None:
        net.load_state_dict(best[1])
    with torch.no_grad():
        net(Xva[:2000])
        dead = [
            float(
                (h.abs().mean(dim=(0, 2, 3)) if h.dim() == 4 else h.abs().mean(0))
                .eq(0)
                .float()
                .mean()
            )
            for h in net.acts
        ]
    row = {
        "classes": STEP * inc,
        "val": best[0],
        "test": accuracy(net, Xte, Yte, classes, mask),
        "seconds": time.time() - t0,
        "steps": steps,
        "replaced": cbp.replaced if cbp else 0,
        "dead_fraction": dead,
        "diverged": diverged,
    }
    results["increments"].append(row)
    results["images_per_second"] = steps * BATCH / (time.time() - t0)
    json.dump(results, open(OUT, "w"))
    print(ALGO, SEED, row, flush=True)
