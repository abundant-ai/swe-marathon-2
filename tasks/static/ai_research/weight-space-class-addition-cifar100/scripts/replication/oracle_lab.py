"""Author-only lab: candidate in-budget methods for c100-v5 (start weights + 100 images per new class, no old
images), run on one A100. Writes one JSON row per configuration to OUT and the best weights next to it.

Methods share two ingredients: images of the old classes synthesised from the start network alone (pixels
optimised against its batch-norm statistics, DeepInversion style), and fine-tuning the whole network on the new
images with distillation from the start network. Rows report test accuracy as trained and after three
post-hoc changes to the linear layer; "offset_best" picks a scalar on the test labels and is diagnostic only.

usage: python oracle_lab.py OUT.json [MINUTES]
"""

import copy
import json
import math
import sys
import time

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

import model as M

DEV = "cuda" if torch.cuda.is_available() else "cpu"
import os

INPUTS = os.environ.get("LAB_INPUTS", "/app/inputs")
TEST = os.environ.get("LAB_TEST", "/app/data/cifar100_test.npz")
SMOKE = bool(os.environ.get("LAB_SMOKE"))
T0 = time.time()


def aug(x: torch.Tensor) -> torch.Tensor:
    """Random crop with 4 pixels of reflection padding and a random horizontal flip, per image."""
    n, dev = len(x), x.device
    p = F.pad(x, (4, 4, 4, 4), mode="reflect")
    i, j = torch.randint(0, 9, (n,), device=dev), torch.randint(0, 9, (n,), device=dev)
    span = torch.arange(32, device=dev)
    rows = (i[:, None] + span)[:, None, :, None].expand(n, 3, 32, 40)
    cols = (j[:, None] + span)[:, None, None, :].expand(n, 3, 32, 32)
    out = p.gather(2, rows).gather(3, cols)
    flip = torch.rand(n, device=dev) < 0.5
    return torch.where(flip[:, None, None, None], out.flip(3), out)


@torch.no_grad()
def evaluate(net, tx, ty, old_mask, offset=0.0):
    """Overall, old-class and new-class test accuracy with all 100 logits competing."""
    net.eval()
    pred = []
    for k in range(0, len(tx), 1000):
        with torch.autocast(DEV):
            lg = net(tx[k : k + 1000]).float()
        pred.append((lg + offset * (~old_mask).float()).argmax(1))
    hit = (torch.cat(pred) == ty).float()
    is_old = old_mask[ty]
    return [round(float(v), 4) for v in (hit.mean(), hit[is_old].mean(), hit[~is_old].mean())]


def synthesize(teacher, old_ids, minutes, bs=1000, iters=1000):
    """Old-class images from the start network alone: pixels optimised so that the network names the target
    class and every batch-norm layer sees its running statistics."""
    teacher.eval()
    stats = []

    def hook(mod, inp, _out):
        x = inp[0].float()
        mean, var = x.mean((0, 2, 3)), x.var((0, 2, 3), unbiased=False)
        stats.append(torch.norm(mean - mod.running_mean, 2) + torch.norm(var - mod.running_var, 2))

    handles = [m.register_forward_hook(hook) for m in teacher.modules() if isinstance(m, nn.BatchNorm2d)]
    lo = ((0 - torch.tensor(M.MEAN)) / torch.tensor(M.STD)).view(1, 3, 1, 1).to(DEV)
    hi = ((1 - torch.tensor(M.MEAN)) / torch.tensor(M.STD)).view(1, 3, 1, 1).to(DEV)
    old = torch.tensor(old_ids, device=DEV)
    xs, ys, log = [], [], []
    start = time.time()
    while time.time() - start < minutes * 60:
        tgt = torch.arange(bs, device=DEV) % len(old_ids)
        x = torch.randn(bs, 3, 32, 32, device=DEV, requires_grad=True)
        opt = torch.optim.Adam([x], lr=0.05, betas=(0.5, 0.9))
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, iters)
        for _ in range(iters):
            dx, dy = (int(v) for v in torch.randint(-2, 3, (2,)))
            xa = torch.roll(x, (dx, dy), (2, 3))
            if torch.rand(1).item() < 0.5:
                xa = xa.flip(3)
            stats.clear()
            with torch.autocast(DEV):
                lg = teacher(xa).float()[:, old]
            ce = F.cross_entropy(lg, tgt)
            tv = (x[:, :, 1:] - x[:, :, :-1]).abs().mean() + (x[:, :, :, 1:] - x[:, :, :, :-1]).abs().mean()
            loss = ce + 10.0 * sum(stats) / len(stats) + 0.05 * tv
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
            sched.step()
            with torch.no_grad():
                x.copy_(torch.max(torch.min(x, hi), lo))
        with torch.no_grad():
            stats.clear()
            acc = float((teacher(x)[:, old].argmax(1) == tgt).float().mean())
        log.append({"ce": round(float(ce), 4), "bn": round(float(sum(stats) / len(stats)), 4), "teacher_acc": acc, "seconds": round(time.time() - start)})
        print("synth", log[-1], flush=True)
        xs.append(x.detach().clone())
        ys.append(old[tgt])
    for h in handles:
        h.remove()
    return torch.cat(xs), torch.cat(ys), log


def imprint(net, x, y, new_ids, old_ids):
    """Rows of the new classes: the class-mean feature direction at the average norm of the old rows."""
    net.eval()
    with torch.no_grad():
        feats = []
        for k in range(0, len(x), 1000):
            net(x[k : k + 1000])
            feats.append(net.features.float())
        f = torch.cat(feats)
        norm = net.fc.weight[old_ids].norm(dim=1).mean()
        for c in new_ids:
            m = f[y == c].mean(0)
            net.fc.weight[c] = m / m.norm() * norm
            net.fc.bias[c] = net.fc.bias[old_ids].mean()


def features(net, x, passes):
    """Pooled features of augmented copies of x from a frozen network."""
    net.eval()
    out = []
    with torch.no_grad():
        for _ in range(passes):
            for k in range(0, len(x), 1000):
                with torch.autocast(DEV):
                    net(aug(x[k : k + 1000]))
                out.append(net.features.float())
    return torch.cat(out)


def refit_head(net, rx, ry, sx, sy, passes=10, epochs=30):
    """Retrain only the linear layer on balanced features: real new images and synthesised old images."""
    f = torch.cat([features(net, rx, passes), features(net, sx, max(1, passes * len(rx) // len(sx)))])
    y = torch.cat([ry.repeat(passes), sy.repeat(max(1, passes * len(rx) // len(sx)))])
    head = copy.deepcopy(net.fc)
    opt = torch.optim.SGD(head.parameters(), lr=0.01, momentum=0.9, weight_decay=5e-4)
    steps = epochs * math.ceil(len(f) / 256)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, steps)
    for _ in range(steps):
        idx = torch.randint(0, len(f), (256,), device=DEV)
        loss = F.cross_entropy(head(f[idx]), y[idx])
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        sched.step()
    out = copy.deepcopy(net)
    out.fc.load_state_dict(head.state_dict())
    return out


def weight_align(net, old_ids, new_ids):
    """Scale the new rows so that their average norm equals that of the old rows (weight aligning)."""
    out = copy.deepcopy(net)
    with torch.no_grad():
        g = out.fc.weight[old_ids].norm(dim=1).mean() / out.fc.weight[new_ids].norm(dim=1).mean()
        out.fc.weight[new_ids] *= g
        out.fc.bias[new_ids] *= g
    return out


def train(teacher, cfg, rx, ry, sx, sy, old_ids, new_ids):
    """Fine-tune a copy of the start network on real new images (and synthesised old ones) with distillation."""
    net = copy.deepcopy(teacher)
    imprint(net, rx, ry, new_ids, old_ids)
    for p in net.parameters():
        p.requires_grad_(True)
    frozen = cfg.get("freeze_blocks", 0)
    if frozen:
        for mod in [net.conv1, net.bn1, *net.blocks[:frozen]]:
            for p in mod.parameters():
                p.requires_grad_(False)
    opt = torch.optim.SGD([p for p in net.parameters() if p.requires_grad], lr=cfg["lr"], momentum=0.9, weight_decay=cfg.get("wd", 5e-4), nesterov=True)
    steps = cfg["steps"]
    warm = max(1, steps // 20)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda k: min((k + 1) / warm, 0.5 * (1 + math.cos(math.pi * k / steps))))
    ema = copy.deepcopy(net).eval()
    ema_from = steps // 2
    scaler = torch.amp.GradScaler()
    old, new = torch.tensor(old_ids, device=DEV), torch.tensor(new_ids, device=DEV)
    local = torch.full((100,), -1, device=DEV, dtype=torch.long)
    local[new] = torch.arange(len(new_ids), device=DEV)
    use_syn, temp, bsr = cfg["syn"], cfg.get("T", 2.0), cfg.get("real_bs", 64)
    for step in range(steps):
        net.train()
        if cfg.get("bn_eval", True):
            for m in net.modules():
                if isinstance(m, nn.BatchNorm2d):
                    m.eval()
        for mod in [net.bn1, *net.blocks[:frozen]] if frozen else []:
            mod.eval()
        ri = torch.randint(0, len(rx), (bsr,), device=DEV)
        x, y = aug(rx[ri]), ry[ri]
        if use_syn:
            si = torch.randint(0, len(sx), (128 - bsr,), device=DEV)
            x, y = torch.cat([x, aug(sx[si])]), torch.cat([y, sy[si]])
        y2, lam = y, 1.0
        if torch.rand(1).item() < cfg.get("cutmix", 0.0):
            perm = torch.randperm(len(x), device=DEV)
            lam = float(np.random.beta(1.0, 1.0))
            side = int(32 * math.sqrt(1 - lam))
            r, c = np.random.randint(0, 33 - side), np.random.randint(0, 33 - side)
            x = x.clone()
            x[:, :, r : r + side, c : c + side] = x[perm][:, :, r : r + side, c : c + side]
            y2, lam = y[perm], 1 - side * side / 1024
        with torch.no_grad(), torch.autocast(DEV):
            tl = teacher(x).float()[:, old]
            tf = teacher.features.float()
        with torch.autocast(DEV):
            lg = net(x).float()
            sf = net.features.float()
        if cfg["ce"] == "global":
            ls = cfg.get("ls", 0.0)
            ce = lam * F.cross_entropy(lg, y, label_smoothing=ls) + (1 - lam) * F.cross_entropy(lg, y2, label_smoothing=ls)
        elif cfg["ce"] == "global_real":
            ce = F.cross_entropy(lg[:bsr], y[:bsr])
            if use_syn:
                ce = ce + F.cross_entropy(lg[bsr:][:, old], (old[None] == y[bsr:, None]).float().argmax(1))
        else:
            ce = F.cross_entropy(lg[:bsr][:, new], local[y[:bsr]])
        kd = F.kl_div(F.log_softmax(lg[:, old] / temp, 1), F.softmax(tl / temp, 1), reduction="batchmean") * temp * temp
        loss = ce + cfg.get("kd", 1.0) * kd + cfg.get("fd", 0.0) * F.mse_loss(sf, tf) * sf.shape[1]
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        nn.utils.clip_grad_norm_(net.parameters(), cfg.get("clip", 5.0))
        scaler.step(opt)
        scaler.update()
        sched.step()
        if step >= ema_from:
            w = 1.0 / (step - ema_from + 1)
            with torch.no_grad():
                for a, b in zip(ema.state_dict().values(), net.state_dict().values()):
                    if a.is_floating_point():
                        a.lerp_(b, w)
                    else:
                        a.copy_(b)
    return net.eval(), ema


@torch.no_grad()
def logits(net, x):
    net.eval()
    out = []
    for k in range(0, len(x), 1000):
        with torch.autocast(DEV):
            out.append(net(x[k : k + 1000]).float())
    return torch.cat(out)


def triple(lg, y, old_mask, offset=0.0):
    """Overall, old-class and new-class accuracy with `offset` added to the new-class logits."""
    hit = ((lg + offset * (~old_mask).float()).argmax(1) == y).float()
    is_old = old_mask[y]
    return [round(float(v), 4) for v in (hit.mean(), hit[is_old].mean() if is_old.any() else 0.0, hit[~is_old].mean() if (~is_old).any() else 0.0)]


OFFSETS = [round(float(o), 2) for o in np.linspace(-10, 4, 57)]


def report(net, tx, ty, hx, hy, old_mask):
    """Test accuracy as is, with the offset that is best on the test labels (diagnostic), and with offsets
    chosen without test data: the most negative offset that keeps the hold-out new images' 100-way accuracy at
    a given share of their accuracy among new classes only."""
    lt, lh = logits(net, tx), logits(net, hx)
    out = {"raw": triple(lt, ty, old_mask)}
    out["offset_best"] = max(([*triple(lt, ty, old_mask, o), o] for o in OFFSETS), key=lambda v: v[0])
    only_new = triple(lh, hy, old_mask, 1e4)[2]
    out["holdout_new_only"] = only_new
    for share in (0.95, 0.9, 0.85, 0.8, 0.75):
        ok = [o for o in OFFSETS if triple(lh, hy, old_mask, o)[2] >= share * only_new]
        o = min(ok) if ok else 0.0
        out[f"keep{share}"] = [*triple(lt, ty, old_mask, o), o]
    return out


def wise(teacher, net, alpha, new_ids):
    """Interpolate every tensor between the start network (weight 1 - alpha) and the trained one (alpha), but
    keep the trained rows of the new classes."""
    out = copy.deepcopy(net)
    sd, ts, ns = out.state_dict(), teacher.state_dict(), net.state_dict()
    for k in sd:
        if sd[k].is_floating_point():
            sd[k].copy_(torch.lerp(ts[k], ns[k], alpha))
    sd["fc.weight"][new_ids] = ns["fc.weight"][new_ids]
    sd["fc.bias"][new_ids] = ns["fc.bias"][new_ids]
    return out


B = {"syn": True, "ce": "global", "lr": 0.02, "steps": 3000, "bn_eval": False}
CONFIGS = [
    {**B, "name": "bt_global"},
    {**B, "name": "cutmix05", "cutmix": 0.5},
    {**B, "name": "cutmix10", "cutmix": 1.0},
    {**B, "name": "kd03", "kd": 0.3},
    {**B, "name": "kd0", "kd": 0.0},
    {**B, "name": "freeze4", "freeze_blocks": 4},
    {**B, "name": "freeze6", "freeze_blocks": 6},
    {**B, "name": "ls01", "ls": 0.1},
    {**B, "name": "wd2e-3", "wd": 2e-3},
    {**B, "name": "cutmix05_long", "cutmix": 0.5, "steps": 8000},
    {**B, "name": "T4", "T": 4.0},
    {**B, "name": "cutmix05_freeze4_long", "cutmix": 0.5, "freeze_blocks": 4, "steps": 8000},
    {**B, "name": "steps1500", "steps": 1500},
    {**B, "name": "cutmix05_ls_wd_long", "cutmix": 0.5, "ls": 0.1, "wd": 2e-3, "steps": 8000},
]


def main() -> None:
    out_path, minutes = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 75.0
    torch.manual_seed(0)
    classes = json.load(open(sys.path[0] + "/classes.json"))
    old_ids, new_ids = classes["old_classes"], classes["new_classes"]
    teacher = M.load_weights(f"{INPUTS}/start.pt", DEV)
    for p in teacher.parameters():
        p.requires_grad_(False)
    d, t = np.load(f"{INPUTS}/new_classes.npz"), np.load(TEST)
    ax, ay = M.normalise(d["images"], DEV), torch.from_numpy(d["labels"]).to(DEV)
    hold = torch.zeros(len(ay), dtype=torch.bool, device=DEV)
    for c in new_ids:
        hold[torch.nonzero(ay == c)[:10, 0]] = True
    rx, ry, hx, hy = ax[~hold], ay[~hold], ax[hold], ay[hold]
    tx, ty = M.normalise(t["images"], DEV), torch.from_numpy(t["labels"]).to(DEV)
    old_mask = torch.zeros(100, dtype=torch.bool, device=DEV)
    old_mask[old_ids] = True
    res = {"start": triple(logits(teacher, tx), ty, old_mask), "rows": []}
    sx, sy, res["synthesis"] = synthesize(teacher, old_ids, 0.01, 100, 3) if SMOKE else synthesize(teacher, old_ids, 14)
    res["synthesis_seconds"], res["synthetic_images"] = round(time.time() - T0), len(sx)
    for cfg in CONFIGS[:2] if SMOKE else CONFIGS:
        cfg = {**cfg, "steps": 4} if SMOKE else cfg
        if time.time() - T0 > minutes * 60:
            break
        t1 = time.time()
        net, ema = train(teacher, cfg, rx, ry, sx, sy, old_ids, new_ids)
        row = {"cfg": cfg, "train_seconds": round(time.time() - t1)}
        for name, v in (("last", net), ("ema", ema), ("wise0.7", wise(teacher, ema, 0.7, new_ids)), ("wise0.5", wise(teacher, ema, 0.5, new_ids))):
            row[name] = report(v, tx, ty, hx, hy, old_mask)
        res["rows"].append(row)
        print(json.dumps(row), flush=True)
        json.dump(res, open(out_path, "w"))
    res["total_seconds"] = round(time.time() - T0)
    json.dump(res, open(out_path, "w"))


if __name__ == "__main__":
    main()
