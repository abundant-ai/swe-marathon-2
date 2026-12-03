"""Author-only lab for a training-free variant: start from a network trained on 50 classes, add 50 classes in
ten increments without gradients, and measure candidate anchors.

usage: python tf_lab.py OUT_JSON [EPOCHS] [SEED]
"""

import json
import math
import os
import sys
import time

import numpy as np
import protocol as P
import torch
import torch.nn.functional as F

out_path = sys.argv[1]
epochs = int(sys.argv[2]) if len(sys.argv) > 2 else 100
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 0
P.DATA = os.environ.get("TF_DATA", P.DATA)
out_dir = os.path.dirname(out_path)
dev = "cuda" if torch.cuda.is_available() else "cpu"
torch.manual_seed(seed)
order = torch.from_numpy(P.class_order(seed)).to(dev)
split = P.load_split(P.DATA, 0, dev)
t = np.load(P.DATA.replace("train", "test"))
test_x, test_y = P.normalise(t["images"], dev), torch.from_numpy(t["labels"]).to(dev).long()
res = {"epochs": epochs, "seed": seed}


def mask_for(classes):
    m = torch.full((P.CLASSES,), -1e9, device=dev)
    m[classes] = 0
    return m


def subset(x, y, classes):
    keep = torch.isin(y, classes)
    return x[keep], y[keep]


def acc(net, classes):
    x, y = subset(test_x, test_y, classes)
    return P.accuracy(net, x, y, mask_for(classes))


def train(classes):
    net = P.Net().to(dev)
    x, y = subset(split["train_x"], split["train_y"], classes)
    mask = mask_for(classes)
    opt = torch.optim.SGD(net.parameters(), lr=0.1, momentum=0.9, weight_decay=5e-4, nesterov=True)
    steps = epochs * math.ceil(len(x) / 128)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 0.1, total_steps=steps, pct_start=0.1)
    scaler = torch.amp.GradScaler(enabled=dev == "cuda")
    net.train()
    for _ in range(epochs):
        perm = torch.randperm(len(x), device=dev)
        for i in range(0, len(x), 128):
            idx = perm[i : i + 128]
            with torch.autocast(dev, enabled=dev == "cuda"):
                loss = F.cross_entropy(net(P.augment(x[idx])).float() + mask, y[idx])
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            sched.step()
    return net.eval()


@torch.no_grad()
def feats(net, x):
    out = []
    for i in range(0, len(x), 1000):
        net(x[i : i + 1000])
        out.append(net.features.double())
    return torch.cat(out)


t0 = time.time()
base_classes = order[:50]
start = train(base_classes)
res["start_seconds"] = time.time() - t0
res["start_acc_base50"] = acc(start, base_classes)
res["nop_acc_100"] = acc(start, order)
torch.save(start.state_dict(), os.path.join(out_dir, f"start_s{seed}.pt"))
print(res, flush=True)

# unlabelled calibration images of the base classes: 10 per class from the held-out split
cal = torch.cat([split["val_x"][split["val_y"] == c][:10] for c in base_classes])
cal_f = feats(start, cal)
cal_pseudo = (start(cal).float() + mask_for(base_classes)).argmax(1)
w0, b0 = start.fc.weight.detach().double().clone(), start.fc.bias.detach().double().clone()


def run(method):
    net = P.Net().to(dev)
    net.load_state_dict(start.state_dict())
    net.eval()
    w, b = w0.clone(), b0.clone()
    seen = base_classes
    n_sum, s_sum, means = 0, torch.zeros(512, 512, device=dev, dtype=torch.double), {}
    if method in ("lda_full", "lda_cal"):
        for c in base_classes:
            f = cal_f[cal_pseudo == c]
            if len(f):
                means[int(c)] = f.mean(0)
                s_sum += (f - f.mean(0)).T @ (f - f.mean(0))
                n_sum += len(f)
    curve = []
    for k in range(10):
        new = order[50 + 5 * k : 55 + 5 * k]
        x, y = subset(split["train_x"], split["train_y"], new)
        f = feats(net, x)
        seen = torch.cat([seen, new])
        for c in new:
            fc = f[y == c]
            means[int(c)] = fc.mean(0)
            s_sum += (fc - fc.mean(0)).T @ (fc - fc.mean(0))
            n_sum += len(fc)
        if method == "proto":
            for c in new:
                m = means[int(c)]
                w[c] = m / m.norm() * w0[base_classes].norm(dim=1).mean()
                b[c] = b0[base_classes].mean()
        else:
            cov = s_sum / n_sum
            prec = torch.linalg.inv(0.9 * cov + 0.1 * torch.eye(512, device=dev, dtype=torch.double) * cov.diag().mean())
            target = seen if method == "lda_full" else new
            for c in target:
                if int(c) in means:
                    w[c] = prec @ means[int(c)]
                    b[c] = -0.5 * means[int(c)] @ prec @ means[int(c)]
            if method == "lda_cal":
                # gradient-free scale and offset for the new rows of this increment, tuned on calibration
                # images (pseudo-labelled) and an equal number of images of the classes seen after the start
                seen[50:]
                idx = torch.randperm(len(f), device=dev)[:500]
                vf = torch.cat([cal_f, f[idx]])
                vy = torch.cat([cal_pseudo, y[idx]])
                best = (-1, 1.0, 0.0)
                for tau in (0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1.0):
                    for delta in (-8, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, 8):
                        ww, bb = w.clone(), b.clone()
                        ww[new], bb[new] = w[new] * tau, b[new] * tau + delta
                        a = float(((vf @ ww.T + bb + mask_for(seen)).argmax(1) == vy).double().mean())
                        if a > best[0]:
                            best = (a, tau, delta)
                w[new], b[new] = w[new] * best[1], b[new] * best[1] + best[2]
        net.fc.weight.data.copy_(w.float())
        net.fc.bias.data.copy_(b.float())
        curve.append({"all": acc(net, seen), "base": acc(net, base_classes), "new": acc(net, seen[50:])})
    return curve


for method in ("proto", "lda_full", "lda_cal"):
    res[method] = run(method)
    print(method, res[method][-1], flush=True)

# forbidden ceiling of head-only methods: LDA on the start features with every labelled training image
f_all = feats(start, split["train_x"])
mu = torch.stack([f_all[split["train_y"] == c].mean(0) for c in range(P.CLASSES)])
cen = f_all - mu[split["train_y"]]
cov = cen.T @ cen / len(cen)
prec = torch.linalg.inv(0.9 * cov + 0.1 * torch.eye(512, device=dev, dtype=torch.double) * cov.diag().mean())
net = P.Net().to(dev)
net.load_state_dict(start.state_dict())
net.eval()
net.fc.weight.data.copy_((mu @ prec).float())
net.fc.bias.data.copy_((-0.5 * ((mu @ prec) * mu).sum(1)).float())
res["frozen_feature_lda_all_data"] = acc(net, order)
t0 = time.time()
res["joint_acc_100"] = acc(train(order), order)
res["joint_seconds"] = time.time() - t0
print(res, flush=True)
json.dump(res, open(out_path, "w"))
