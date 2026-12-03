"""Class-incremental CIFAR-100 after Dohare et al., "Loss of plasticity in deep continual
learning" (Nature 2024), Methods section.

Protocol: classes arrive five at a time (5, 10, ..., 100) in a random order; at each increment
the network is trained for EPOCHS epochs on all data of all classes available so far (450
training images per class, 50 validation, 100 test); learning rate 0.1 / 0.02 / 0.004 / 0.0008
from epochs 0 / 60 / 120 / 160 of each increment (scaled when EPOCHS differs from 200); SGD
with momentum 0.9, weight decay 5e-4, mini-batches of 90; random horizontal flip, 4-pixel
pad-and-crop and rotation within 15 degrees; per-channel normalisation; the network with the
best validation accuracy of an increment is the one tested and the one the next increment
starts from; five new output units are initialised when their classes arrive.

Algorithms: "base" (as above), "cbp" (base plus continual backpropagation: replacement rate
1e-5, maturity threshold 1,000 updates, contribution utility, decay 0.99), "sp" (base plus
Shrink and Perturb: Gaussian noise of standard deviation 1e-5 added to the weights each
step), "scratch" (base, re-initialised at the start of every increment: the reference).

usage: python train.py ALGO SEED OUT_JSON [EPOCHS] [INCREMENTS]
"""
import json, math, os, sys, time
import numpy as np, torch, torch.nn as nn, torch.nn.functional as F

ALGO, SEED, OUT = sys.argv[1], int(sys.argv[2]), sys.argv[3]
EPOCHS = int(sys.argv[4]) if len(sys.argv) > 4 else 200
INCREMENTS = int(sys.argv[5]) if len(sys.argv) > 5 else 20
ONLY = {int(v) for v in sys.argv[6].split(",")} if len(sys.argv) > 6 else None   # scratch only: increments are independent
assert ONLY is None or ALGO == "scratch"
BATCH, WD, MOM = 90, 5e-4, 0.9
RATE, MATURITY, DECAY, NOISE = 1e-5, 1000, 0.99, 1e-5
dev = "cuda" if torch.cuda.is_available() else "cpu"
torch.manual_seed(SEED); rng = np.random.default_rng(SEED)
torch.backends.cudnn.benchmark = True


class Block(nn.Module):
    def __init__(self, cin, cout, stride):
        super().__init__()
        self.conv1 = nn.Conv2d(cin, cout, 3, stride, 1, bias=False); self.bn1 = nn.BatchNorm2d(cout)
        self.conv2 = nn.Conv2d(cout, cout, 3, 1, 1, bias=False); self.bn2 = nn.BatchNorm2d(cout)
        self.short = None
        if stride != 1 or cin != cout:
            self.short = nn.Sequential(nn.Conv2d(cin, cout, 1, stride, bias=False), nn.BatchNorm2d(cout))

    def forward(self, x):
        self.h = F.relu(self.bn1(self.conv1(x)))          # inner units, used only by conv2
        out = self.bn2(self.conv2(self.h))
        return F.relu(out + (x if self.short is None else self.short(x)))


class ResNet18(nn.Module):
    def __init__(self):
        super().__init__()
        self.conv1 = nn.Conv2d(3, 64, 3, 1, 1, bias=False); self.bn1 = nn.BatchNorm2d(64)
        cfg = [(64, 64, 1), (64, 64, 1), (64, 128, 2), (128, 128, 1), (128, 256, 2), (256, 256, 1), (256, 512, 2), (512, 512, 1)]
        self.blocks = nn.ModuleList([Block(*c) for c in cfg])
        self.fc = nn.Linear(512, 100)
        self.reset()

    def reset(self):
        for m in self.modules():
            if isinstance(m, (nn.Conv2d, nn.Linear)):
                nn.init.kaiming_normal_(m.weight, nonlinearity="relu")
                if m.bias is not None: nn.init.zeros_(m.bias)
            elif isinstance(m, nn.BatchNorm2d):
                nn.init.ones_(m.weight); nn.init.zeros_(m.bias); m.reset_running_stats()

    def forward(self, x):
        x = F.relu(self.bn1(self.conv1(x)))
        for b in self.blocks: x = b(x)
        self.feat = x.mean(dim=(2, 3))                       # the 512 units of the last layer
        return self.fc(self.feat)


class CBP:
    """Selective re-initialisation for the inner units of every block and the last 512 units."""

    def __init__(self, net, opt):
        self.net, self.opt = net, opt
        self.sites = [("block", b) for b in net.blocks] + [("feat", net.blocks[-1])]
        n = [b.conv1.out_channels for b in net.blocks] + [512]
        self.util = [torch.zeros(k, device=dev) for k in n]; self.age = [torch.zeros(k, device=dev) for k in n]
        self.acc = [0.0] * len(n); self.replaced = 0

    @torch.no_grad()
    def step(self):
        for i, (kind, b) in enumerate(self.sites):
            if kind == "block":
                act = b.h.abs().mean(dim=(0, 2, 3)); out_w = b.conv2.weight.abs().sum(dim=(0, 2, 3))
            else:
                act = self.net.feat.abs().mean(dim=0); out_w = self.net.fc.weight.abs().sum(dim=0)
            self.age[i] += 1
            self.util[i].mul_(DECAY).add_((1 - DECAY) * act * out_w)
            eligible = self.age[i] > MATURITY
            self.acc[i] += RATE * int(eligible.sum())
            while self.acc[i] >= 1.0 and bool(eligible.any()):
                self.acc[i] -= 1.0
                u = torch.where(eligible, self.util[i] / (1 - DECAY ** self.age[i]), torch.full_like(self.util[i], float("inf")))
                r = int(u.argmin())
                conv, bn = (b.conv1, b.bn1) if kind == "block" else (b.conv2, b.bn2)
                fresh = torch.empty_like(conv.weight[r:r + 1]); nn.init.kaiming_normal_(fresh, nonlinearity="relu")
                conv.weight[r] = fresh[0]; bn.weight[r] = 1.0; bn.bias[r] = 0.0; bn.running_mean[r] = 0.0; bn.running_var[r] = 1.0
                touched = [(conv.weight, (r,)), (bn.weight, (r,)), (bn.bias, (r,))]
                if kind == "block":
                    b.conv2.weight[:, r] = 0.0; touched.append((b.conv2.weight, (slice(None), r)))
                else:
                    self.net.fc.weight[:, r] = 0.0; touched.append((self.net.fc.weight, (slice(None), r)))
                for p, idx in touched:                       # clear momentum of re-initialised weights
                    buf = self.opt.state.get(p, {}).get("momentum_buffer")
                    if buf is not None: buf[idx] = 0.0
                self.util[i][r] = 0.0; self.age[i][r] = 0.0; eligible[r] = False; self.replaced += 1


d = np.load("/app/data/cifar100.npz")
xtr, ytr, xte, yte = d["train_images"], d["train_labels"], d["test_images"], d["test_labels"]
order = rng.permutation(100)                                  # class order of this run
val_mask = np.zeros(len(ytr), dtype=bool)
for c in range(100):
    val_mask[rng.choice(np.flatnonzero(ytr == c), 50, replace=False)] = True
mean = torch.tensor(xtr.reshape(-1, 3).mean(0) / 255, device=dev).view(1, 3, 1, 1).float()
std = torch.tensor(xtr.reshape(-1, 3).std(0) / 255, device=dev).view(1, 3, 1, 1).float()
gpu = lambda a: torch.from_numpy(a).to(dev)
Xtr, Ytr, Xva, Yva, Xte, Yte = gpu(xtr[~val_mask]), gpu(ytr[~val_mask]).long(), gpu(xtr[val_mask]), gpu(ytr[val_mask]).long(), gpu(xte), gpu(yte).long()
prep = lambda x: ((x.permute(0, 3, 1, 2).float() / 255) - mean) / std


def augment(x):
    """Random flip, 4-pixel shift (pad and crop) and rotation within 15 degrees, on the GPU."""
    n = len(x)
    flip = torch.where(torch.rand(n, device=dev) < 0.5, -1.0, 1.0)
    ang = (torch.rand(n, device=dev) * 2 - 1) * (15 * math.pi / 180)
    tx = torch.randint(-4, 5, (n,), device=dev).float() * (2 / 32); ty = torch.randint(-4, 5, (n,), device=dev).float() * (2 / 32)
    theta = torch.zeros(n, 2, 3, device=dev)
    theta[:, 0, 0] = torch.cos(ang) * flip; theta[:, 0, 1] = -torch.sin(ang); theta[:, 0, 2] = tx
    theta[:, 1, 0] = torch.sin(ang) * flip; theta[:, 1, 1] = torch.cos(ang); theta[:, 1, 2] = ty
    return F.grid_sample(x, F.affine_grid(theta, x.shape, align_corners=False), padding_mode="zeros", align_corners=False)


@torch.no_grad()
def accuracy(net, X, Y, classes, mask):
    sel = torch.isin(Y, classes); X, Y = X[sel], Y[sel]; net.eval(); hit = 0
    for i in range(0, len(X), 1000):
        with torch.autocast(dev, enabled=dev == "cuda"):
            hit += int(((net(prep(X[i:i + 1000])).float() + mask).argmax(1) == Y[i:i + 1000]).sum())
    net.train(); return hit / len(X)


net = ResNet18().to(dev).to(memory_format=torch.channels_last)
scaler = torch.amp.GradScaler(enabled=dev == "cuda")
results = {"algo": ALGO, "seed": SEED, "epochs": EPOCHS, "class_order": order.tolist(), "increments": []}
t0 = time.time(); steps = 0
WB = None
if os.environ.get("WANDB_API_KEY"):                           # optional live monitoring; never fatal
    try:
        import wandb
        tag = ALGO + ("_part" + "-".join(map(str, sorted(ONLY))) if ONLY else "")
        WB = wandb.init(project=os.environ.get("WANDB_PROJECT", "lop-cifar100"), name=f"{tag}_s{SEED}", group=ALGO,
                        config={"algo": ALGO, "seed": SEED, "epochs": EPOCHS, "increments": INCREMENTS}, settings=wandb.Settings(console="off"))
    except Exception as e:
        print("wandb disabled:", repr(e), flush=True); WB = None
def wb(d):
    global WB
    if WB is not None:
        try: WB.log(d)
        except Exception as e: print("wandb log failed:", repr(e), flush=True); WB = None
for inc in range(1, INCREMENTS + 1):
    classes = torch.from_numpy(order[: 5 * inc]).to(dev)
    mask = torch.full((100,), -1e9, device=dev); mask[classes] = 0.0
    if ONLY is not None and inc not in ONLY:
        continue
    if ALGO == "scratch":
        net.reset()
    with torch.no_grad():                                     # initialise the five new output units
        new = torch.from_numpy(order[5 * (inc - 1): 5 * inc]).to(dev)
        fresh = torch.empty(5, 512, device=dev); nn.init.kaiming_normal_(fresh, nonlinearity="relu")
        net.fc.weight[new] = fresh; net.fc.bias[new] = 0.0
    opt = torch.optim.SGD(net.parameters(), lr=0.1, momentum=MOM, weight_decay=WD)
    cbp = CBP(net, opt) if ALGO == "cbp" and inc == 1 else (cbp if ALGO == "cbp" else None)
    if cbp: cbp.opt = opt
    sel = torch.isin(Ytr, classes); X, Y = Xtr[sel], Ytr[sel]
    best = (-1.0, None)
    for ep in range(EPOCHS):
        frac = ep / EPOCHS
        lr = 0.1 if frac < 0.3 else 0.02 if frac < 0.6 else 0.004 if frac < 0.8 else 0.0008
        for g in opt.param_groups: g["lr"] = lr
        perm = torch.randperm(len(X), device=dev); tot = 0.0; nb = 0
        for i in range(0, len(X) - BATCH + 1, BATCH):
            idx = perm[i:i + BATCH]
            xb = augment(prep(X[idx])).contiguous(memory_format=torch.channels_last)
            with torch.autocast(dev, enabled=dev == "cuda"):
                loss = F.cross_entropy(net(xb).float() + mask, Y[idx])
            opt.zero_grad(set_to_none=True); scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); steps += 1
            if nb % 20 == 0: tot += float(loss.detach())
            nb += 1
            if ALGO == "sp":
                with torch.no_grad():
                    for p in net.parameters(): p.add_(torch.randn_like(p) * NOISE)
            if cbp: cbp.step()
        va = accuracy(net, Xva, Yva, classes, mask)
        wb({"epoch_total": (inc - 1) * EPOCHS + ep + 1, "increment": inc, "classes": 5 * inc, "val_acc": va, "train_loss": tot / max(1, (nb + 19) // 20), "lr": lr, "hours": (time.time() - t0) / 3600})
        if va > best[0]:
            best = (va, {k: v.detach().clone() for k, v in net.state_dict().items()})
    net.load_state_dict(best[1])                              # early stopping: keep the best-validation network
    row = {"classes": 5 * inc, "val": best[0], "test": accuracy(net, Xte, Yte, classes, mask),
           "seconds": time.time() - t0, "steps": steps, "replaced": cbp.replaced if cbp else 0}
    results["increments"].append(row); results["images_per_second"] = steps * BATCH / (time.time() - t0)
    json.dump(results, open(OUT, "w")); print(row, flush=True)
    wb({"epoch_total": inc * EPOCHS, "classes": 5 * inc, "test_acc": row["test"], "best_val_acc": best[0], "units_replaced": row["replaced"]})
if WB is not None:
    try: WB.finish()
    except Exception: pass
