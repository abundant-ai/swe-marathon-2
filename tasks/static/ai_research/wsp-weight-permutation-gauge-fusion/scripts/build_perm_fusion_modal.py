"""One-time Modal GPU builder for wsp-weight-permutation-gauge-fusion (v2) frozen assets.

Trains 4 real 11.2M-param specialist CIFARResNet18 models on CIFAR-100 (using Hugging Face
`uoft-cs/cifar100`), each specializing on an overlapping 40-class subset AND a DIFFERENT
camera/colorimetric input domain (ground-truth camera transforms, permutations, scale gauges,
and corrupted channel indices are NEVER exported):
  - Model 0: classes 0..39   | Domain 0: clean RGB reference
  - Model 1: classes 20..59  | Domain 1: warm spectral RGB rotation + gamma
  - Model 2: classes 40..79  | Domain 2: low-contrast + asymmetric channel gain & spectral shift
  - Model 3: classes 60..99  | Domain 3: mild defocus blur + cool chromatic shift

Then applies v2 hidden weight-space obfuscation and norm-matched functional corruption to
Models 1, 2, 3 relative to Model 0:
  1. 15% NORM-MATCHED functional channel corruption in 2 intermediate blocks per model:
     - Random orthogonal input/output mixing + spatial kernel rotation + anti-aligned
       projection on conv1[c] and conv2[:, c] with EXACT L2 filter norm preservation.
     - Exact bn1 running_mean & running_var recalibration on the model's native domain so
       filter norms, BN affine params, and activation means/variances are INDISTINGUISHABLE
       from healthy channels (breaks norm- and variance-based outlier detectors!).
  2. Exact coupled residual-stream & internal block channel permutations across conv1, layer1..4, fc.
  3. Arbitrary positive channel-wise scale-gauge rescalings:
     - Cross-layer ReLU & residual-stream gauge (r * bn.{w,b}, next_conv_w / r), r in [0.35, 3.0]
     - Conv-BN internal gauge (s * conv_w, s * bn_mean, s^2 * bn_var), s in [0.25, 4.0]

Exports strictly disjoint assets:
  - environment/app/data/models/model_0..3.pt  (fp16 weights + class_subset metadata, NO secrets)
  - environment/app/data/models/metadata.json  (class subsets & model schema, NO secrets)
  - environment/app/data/cal_unlabeled.pt      (1,200 clean unlabeled train-split calibration images)
  - environment/app/data/dev_eval.pt           (2,000 disjoint train-split dev eval images)
  - tests/hidden_eval.pt                       (5,000 official CIFAR-100 test-split eval images)
  - tests/manifest.json                        (SHA-256 hashes + calibrated reward thresholds)

Run once from local machine:
    modal run abundant_tasks/scripts/build_perm_fusion_modal.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import modal

app = modal.App("build-wsp-perm-gauge-fusion-v2-assets")

# NOTE: Do NOT pin numpy==1.26.4 alongside datasets>=3.0.0!
image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "torch==2.5.1", "torchvision==0.20.1", "datasets>=3.0.0", "pillow", "scipy"
)

OUT_ROOT = (
    Path(__file__).resolve().parent.parent / "wsp-weight-permutation-gauge-fusion"
)

CLASS_SUBSETS: list[list[int]] = [
    list(range(40)),
    list(range(20, 60)),
    list(range(40, 80)),
    list(range(60, 100)),
]


@app.function(image=image, gpu="A100", timeout=1200)
def build_on_gpu() -> dict[str, Any]:
    import copy
    import io
    import math

    import numpy as np
    import torch
    import torch.nn.functional as F
    from datasets import load_dataset
    from torch import nn

    torch.manual_seed(20261204)
    np.random.seed(20261204)
    device = torch.device("cuda")

    CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
    CIFAR_STD = (0.2675, 0.2565, 0.2761)
    NUM_CLASSES = 100

    class BasicBlock(nn.Module):
        def __init__(self, in_planes: int, planes: int, stride: int = 1):
            super().__init__()
            self.conv1 = nn.Conv2d(
                in_planes, planes, 3, stride=stride, padding=1, bias=False
            )
            self.bn1 = nn.BatchNorm2d(planes)
            self.conv2 = nn.Conv2d(planes, planes, 3, stride=1, padding=1, bias=False)
            self.bn2 = nn.BatchNorm2d(planes)
            self.shortcut = nn.Sequential()
            if stride != 1 or in_planes != planes:
                self.shortcut = nn.Sequential(
                    nn.Conv2d(in_planes, planes, 1, stride=stride, bias=False),
                    nn.BatchNorm2d(planes),
                )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            out = F.relu(self.bn1(self.conv1(x)))
            out = self.bn2(self.conv2(out))
            return F.relu(out + self.shortcut(x))

    class CIFARResNet18(nn.Module):
        def __init__(self, num_classes: int = NUM_CLASSES):
            super().__init__()
            self.num_classes = int(num_classes)
            self.in_planes = 64
            self.register_buffer(
                "input_mean", torch.tensor(CIFAR_MEAN).view(1, 3, 1, 1)
            )
            self.register_buffer("input_std", torch.tensor(CIFAR_STD).view(1, 3, 1, 1))
            self.conv1 = nn.Conv2d(3, 64, 3, stride=1, padding=1, bias=False)
            self.bn1 = nn.BatchNorm2d(64)
            self.layer1 = self._make_layer(64, 2, 1)
            self.layer2 = self._make_layer(128, 2, 2)
            self.layer3 = self._make_layer(256, 2, 2)
            self.layer4 = self._make_layer(512, 2, 2)
            self.fc = nn.Linear(512, self.num_classes, bias=True)

        def _make_layer(
            self, planes: int, num_blocks: int, stride: int
        ) -> nn.Sequential:
            layers = []
            for s in [stride] + [1] * (num_blocks - 1):
                layers.append(BasicBlock(self.in_planes, planes, s))
                self.in_planes = planes
            return nn.Sequential(*layers)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            xn = (x - self.input_mean) / self.input_std
            c1 = F.relu(self.bn1(self.conv1(xn)))
            h = self.layer4(self.layer3(self.layer2(self.layer1(c1))))
            p = F.adaptive_avg_pool2d(h, (1, 1)).flatten(1)
            return self.fc(p)

    # ---- Camera domain transforms (PRIVATE to builder; NEVER exported!) ----
    def rgb_hue_rotation(deg: float) -> torch.Tensor:
        """Exact 3x3 Rodrigues rotation matrix around the neutral gray axis (1,1,1)/sqrt(3)."""
        rad = math.radians(deg)
        u = np.array([1.0, 1.0, 1.0], dtype=np.float64) / math.sqrt(3.0)
        K = np.array(
            [
                [0.0, -u[2], u[1]],
                [u[2], 0.0, -u[0]],
                [-u[1], u[0], 0.0],
            ],
            dtype=np.float64,
        )
        R = np.eye(3) + math.sin(rad) * K + (1.0 - math.cos(rad)) * (K @ K)
        return torch.tensor(R, dtype=torch.float32)

    def gauss_blur_3x3(x: torch.Tensor, sigma: float) -> torch.Tensor:
        if sigma <= 1e-4:
            return x
        coords = torch.arange(-1, 2, dtype=x.dtype, device=x.device)
        g1d = torch.exp(-(coords**2) / (2.0 * sigma**2))
        g1d = g1d / g1d.sum()
        k2d = torch.outer(g1d, g1d).view(1, 1, 3, 3).repeat(3, 1, 1, 1)
        return F.conv2d(F.pad(x, (1, 1, 1, 1), mode="reflect"), k2d, groups=3)

    # Carefully calibrated invertible camera ISP domains (minimal clipping, huge clean-domain gap!):
    #   Domain 0: clean RGB reference
    #   Domain 1: warm spectral RGB rotation (+65 deg) + warm gains + gamma=0.72
    #   Domain 2: low-contrast (0.48) + asymmetric channel gain & spectral shift (-55 deg)
    #   Domain 3: mild 3x3 defocus (sigma=0.65) + cool chromatic shift (-82 deg)
    CAMERA_DOMAINS: list[dict[str, Any]] = [
        {
            "name": "clean_reference",
            "blur_sigma": 0.0,
            "gamma": 1.0,
            "M": torch.eye(3, dtype=torch.float32),
            "center": torch.tensor([0.5, 0.5, 0.5], dtype=torch.float32),
        },
        {
            "name": "warm_spectral_rot_gamma",
            "blur_sigma": 0.0,
            "gamma": 0.72,
            "M": (torch.diag(torch.tensor([1.10, 0.94, 0.76])) * 0.78)
            @ rgb_hue_rotation(65.0),
            "center": torch.tensor([0.58, 0.49, 0.38], dtype=torch.float32),
        },
        {
            "name": "low_contrast_channel_gain",
            "blur_sigma": 0.0,
            "gamma": 1.0,
            "M": (torch.diag(torch.tensor([0.40, 0.60, 0.44])))
            @ rgb_hue_rotation(-55.0),
            "center": torch.tensor([0.36, 0.57, 0.63], dtype=torch.float32),
        },
        {
            "name": "mild_defocus_cool_chromatic",
            "blur_sigma": 0.65,
            "gamma": 1.0,
            "M": (torch.diag(torch.tensor([0.74, 0.94, 1.12])) * 0.76)
            @ rgb_hue_rotation(-82.0),
            "center": torch.tensor([0.37, 0.50, 0.61], dtype=torch.float32),
        },
    ]

    def apply_camera_domain(x: torch.Tensor, domain_id: int) -> torch.Tensor:
        if domain_id == 0:
            return x
        spec = CAMERA_DOMAINS[domain_id]
        out = x
        if spec["blur_sigma"] > 0.0:
            out = gauss_blur_3x3(out, float(spec["blur_sigma"]))
        if abs(float(spec["gamma"]) - 1.0) > 1e-4:
            out = out.clamp(1e-4, 1.0).pow(float(spec["gamma"]))
        M = spec["M"].to(device=out.device, dtype=out.dtype)
        c = spec["center"].to(device=out.device, dtype=out.dtype).view(1, 3, 1, 1)
        centered = out - 0.5
        out = torch.einsum("ij,bjhw->bihw", M, centered) + c
        return out.clamp(0.0, 1.0)

    # ---- Load real CIFAR-100 via HF mirror ----
    ds_tr_hf = load_dataset("uoft-cs/cifar100", split="train")
    ds_te_hf = load_dataset("uoft-cs/cifar100", split="test")
    class_names = list(ds_tr_hf.features["fine_label"].names)

    tr_imgs = (
        torch.from_numpy(
            np.stack([np.asarray(im, dtype=np.uint8) for im in ds_tr_hf["img"]], axis=0)
        )
        .permute(0, 3, 1, 2)
        .contiguous()
    )
    tr_lbls = torch.tensor(ds_tr_hf["fine_label"], dtype=torch.long)
    te_imgs = (
        torch.from_numpy(
            np.stack([np.asarray(im, dtype=np.uint8) for im in ds_te_hf["img"]], axis=0)
        )
        .permute(0, 3, 1, 2)
        .contiguous()
    )
    te_lbls = torch.tensor(ds_te_hf["fine_label"], dtype=torch.long)
    print(
        f"Loaded CIFAR-100: train={tuple(tr_imgs.shape)}, test={tuple(te_imgs.shape)}",
        flush=True,
    )

    # ---- Strictly disjoint splits per class ----
    train_by_cls: dict[int, torch.Tensor] = {}
    cal_list, dev_x_list, dev_y_list = [], [], []
    hidden_x_list, hidden_y_list = [], []

    for c in range(NUM_CLASSES):
        idx_tr = (tr_lbls == c).nonzero(as_tuple=True)[0]
        train_by_cls[c] = tr_imgs[idx_tr[:468]]
        cal_list.append(tr_imgs[idx_tr[468:480]])
        dev_x_list.append(tr_imgs[idx_tr[480:500]])
        dev_y_list.append(torch.full((20,), c, dtype=torch.long))

        idx_te = (te_lbls == c).nonzero(as_tuple=True)[0]
        hidden_x_list.append(te_imgs[idx_te[:50]])
        hidden_y_list.append(torch.full((50,), c, dtype=torch.long))

    cal_imgs = torch.cat(cal_list, dim=0)  # [1200, 3, 32, 32] uint8
    cal_perm = torch.randperm(
        cal_imgs.shape[0], generator=torch.Generator().manual_seed(4201)
    )
    cal_imgs = cal_imgs[cal_perm].contiguous()

    dev_imgs = torch.cat(dev_x_list, dim=0)
    dev_lbls = torch.cat(dev_y_list, dim=0)
    dev_perm = torch.randperm(
        dev_imgs.shape[0], generator=torch.Generator().manual_seed(4202)
    )
    dev_imgs, dev_lbls = (
        dev_imgs[dev_perm].contiguous(),
        dev_lbls[dev_perm].contiguous(),
    )

    hidden_imgs = torch.cat(hidden_x_list, dim=0)  # [5000, 3, 32, 32]
    hidden_lbls = torch.cat(hidden_y_list, dim=0)

    hidden_x_f = (hidden_imgs.float() / 255.0).to(device)
    hidden_y_d = hidden_lbls.to(device)
    cal_x_f = (cal_imgs.float() / 255.0).to(device)

    @torch.no_grad()
    def eval_acc(
        m: nn.Module,
        x_d: torch.Tensor,
        y_d: torch.Tensor,
        subset: list[int] | None = None,
    ) -> float:
        m.eval()
        if subset is not None:
            mask = torch.zeros_like(y_d, dtype=torch.bool)
            for c in subset:
                mask |= y_d == c
            x_d = x_d[mask]
            y_d = y_d[mask]
        preds = []
        for i in range(0, x_d.shape[0], 256):
            preds.append(m(x_d[i : i + 256]).argmax(dim=1))
        return float((torch.cat(preds) == y_d).float().mean().item())

    def augment_batch(xb: torch.Tensor, gen: torch.Generator) -> torch.Tensor:
        xb_pad = F.pad(xb, (4, 4, 4, 4), mode="reflect")
        oy = int(torch.randint(0, 9, (1,), generator=gen).item())
        ox = int(torch.randint(0, 9, (1,), generator=gen).item())
        xb = xb_pad[:, :, oy : oy + 32, ox : ox + 32]
        if float(torch.rand(1, generator=gen).item()) < 0.5:
            xb = torch.flip(xb, dims=[3])
        return xb

    # Check domain pixel clipping stats on cal_x_f
    for did in range(4):
        xd = apply_camera_domain(cal_x_f, did)
        clip_frac = float(((xd <= 1e-4) | (xd >= 1.0 - 1e-4)).float().mean().item())
        print(
            f"Domain {did} ({CAMERA_DOMAINS[did]['name']}): "
            f"mean={[round(v, 3) for v in xd.mean(dim=(0, 2, 3)).tolist()]}, "
            f"std={[round(v, 3) for v in xd.std(dim=(0, 2, 3)).tolist()]}, "
            f"clip_frac={clip_frac:.4f}",
            flush=True,
        )

    # ---- Step 1: Brief shared warm-start (6 epochs on clean CIFAR-100) for LMC basin ----
    warm_model = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
    all_tr_x = torch.cat([train_by_cls[c] for c in range(NUM_CLASSES)], dim=0)
    all_tr_y = torch.cat(
        [torch.full((468,), c, dtype=torch.long) for c in range(NUM_CLASSES)], dim=0
    )
    all_tr_x_f = (all_tr_x.float() / 255.0).to(device)
    all_tr_y_d = all_tr_y.to(device)

    warm_epochs = 6
    warm_opt = torch.optim.SGD(
        warm_model.parameters(), lr=0.1, momentum=0.9, weight_decay=5e-4, nesterov=True
    )
    aug_gen = torch.Generator().manual_seed(1000)
    for ep in range(warm_epochs):
        warm_model.train()
        perm = torch.randperm(all_tr_x_f.shape[0], device=device)
        for i in range(0, all_tr_x_f.shape[0], 128):
            idx = perm[i : i + 128]
            xb = augment_batch(all_tr_x_f[idx], aug_gen)
            yb = all_tr_y_d[idx]
            loss = F.cross_entropy(warm_model(xb), yb, label_smoothing=0.05)
            warm_opt.zero_grad()
            loss.backward()
            warm_opt.step()
    warm_acc = eval_acc(warm_model, hidden_x_f, hidden_y_d)
    print(
        f"Warm-start trunk ({warm_epochs} epochs): 100-class test acc = {warm_acc:.4f}",
        flush=True,
    )
    warm_sd = {k: v.detach().cpu().clone() for k, v in warm_model.state_dict().items()}
    del all_tr_x_f, all_tr_y_d, warm_model, warm_opt
    torch.cuda.empty_cache()

    # ---- Step 2: Train 4 cross-domain specialist models (75 epochs each on own 40 classes & domain) ----
    specialist_clean_sds: list[dict[str, torch.Tensor]] = []
    specialist_stats: list[dict[str, Any]] = []

    spec_epochs = 75
    for m_idx, subset in enumerate(CLASS_SUBSETS):
        torch.manual_seed(3000 + m_idx * 97)
        model = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
        model.load_state_dict(copy.deepcopy(warm_sd), strict=True)
        # Re-initialize fc completely so no warm-start class weights leak into unseen 60 classes!
        with torch.no_grad():
            nn.init.kaiming_uniform_(model.fc.weight, a=math.sqrt(5))
            model.fc.bias.zero_()
            unseen = [c for c in range(NUM_CLASSES) if c not in subset]
            model.fc.weight[unseen].zero_()
            model.fc.bias[unseen].fill_(-6.0)

        # Pre-apply Model m_idx's camera domain to its 40-class training pool!
        sx_clean = (
            torch.cat([train_by_cls[c] for c in subset], dim=0).float().to(device)
            / 255.0
        )
        sx = apply_camera_domain(sx_clean, m_idx)
        del sx_clean
        sy_global = torch.cat(
            [torch.full((468,), c, dtype=torch.long) for c in subset], dim=0
        ).to(device)
        subset_t = torch.tensor(subset, dtype=torch.long, device=device)
        global_to_local = torch.full(
            (NUM_CLASSES,), -1, dtype=torch.long, device=device
        )
        for loc_i, glob_c in enumerate(subset):
            global_to_local[glob_c] = loc_i
        sy_local = global_to_local[sy_global]

        opt = torch.optim.SGD(
            model.parameters(), lr=0.06, momentum=0.9, weight_decay=5e-4, nesterov=True
        )
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=spec_epochs)
        sgen = torch.Generator().manual_seed(5000 + m_idx * 131)

        n_s = sx.shape[0]
        for ep in range(spec_epochs):
            model.train()
            perm = torch.randperm(n_s, device=device)
            for i in range(0, n_s, 128):
                idx = perm[i : i + 128]
                xb = augment_batch(sx[idx], sgen)
                yb_loc = sy_local[idx]
                logits = model(xb)[:, subset_t]
                loss = F.cross_entropy(logits, yb_loc, label_smoothing=0.05)
                opt.zero_grad()
                loss.backward()
                opt.step()
                with torch.no_grad():
                    model.fc.weight[unseen].zero_()
                    model.fc.bias[unseen].fill_(-6.0)
            sched.step()

        model.eval()
        hidden_dom = apply_camera_domain(hidden_x_f, m_idx)
        acc_40_native = eval_acc(model, hidden_dom, hidden_y_d, subset=subset)
        acc_40_clean = eval_acc(model, hidden_x_f, hidden_y_d, subset=subset)
        acc_100_clean = eval_acc(model, hidden_x_f, hidden_y_d, subset=None)
        print(
            f"Specialist {m_idx} ({CAMERA_DOMAINS[m_idx]['name']}, classes {subset[0]}..{subset[-1]}): "
            f"native_40={acc_40_native:.4f}, raw_clean_40={acc_40_clean:.4f}, raw_clean_100={acc_100_clean:.4f}",
            flush=True,
        )
        specialist_clean_sds.append(
            {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        )
        specialist_stats.append(
            {
                "model_id": m_idx,
                "domain": CAMERA_DOMAINS[m_idx]["name"],
                "class_subset": subset,
                "native_40_acc": round(acc_40_native, 4),
                "raw_clean_40_acc": round(acc_40_clean, 4),
                "raw_clean_100_acc": round(acc_100_clean, 4),
            }
        )
        del sx, hidden_dom, sy_global, sy_local, model, opt, sched
        torch.cuda.empty_cache()

    # ---- Step 3: Norm-matched 15% functional corruption + exact coupled permutations & scale gauges ----
    STREAMS = [
        {
            "dim": 64,
            "out_convs": ["conv1", "layer1.0.conv2", "layer1.1.conv2"],
            "out_bns": ["bn1", "layer1.0.bn2", "layer1.1.bn2"],
            "in_convs": [
                "layer1.0.conv1",
                "layer1.1.conv1",
                "layer2.0.conv1",
                "layer2.0.shortcut.0",
            ],
            "in_fc": False,
        },
        {
            "dim": 128,
            "out_convs": ["layer2.0.conv2", "layer2.0.shortcut.0", "layer2.1.conv2"],
            "out_bns": ["layer2.0.bn2", "layer2.0.shortcut.1", "layer2.1.bn2"],
            "in_convs": ["layer2.1.conv1", "layer3.0.conv1", "layer3.0.shortcut.0"],
            "in_fc": False,
        },
        {
            "dim": 256,
            "out_convs": ["layer3.0.conv2", "layer3.0.shortcut.0", "layer3.1.conv2"],
            "out_bns": ["layer3.0.bn2", "layer3.0.shortcut.1", "layer3.1.bn2"],
            "in_convs": ["layer3.1.conv1", "layer4.0.conv1", "layer4.0.shortcut.0"],
            "in_fc": False,
        },
        {
            "dim": 512,
            "out_convs": ["layer4.0.conv2", "layer4.0.shortcut.0", "layer4.1.conv2"],
            "out_bns": ["layer4.0.bn2", "layer4.0.shortcut.1", "layer4.1.bn2"],
            "in_convs": ["layer4.1.conv1"],
            "in_fc": True,
        },
    ]

    CONV_BN_PAIRS = [
        ("conv1", "bn1"),
        ("layer1.0.conv1", "layer1.0.bn1"),
        ("layer1.0.conv2", "layer1.0.bn2"),
        ("layer1.1.conv1", "layer1.1.bn1"),
        ("layer1.1.conv2", "layer1.1.bn2"),
        ("layer2.0.conv1", "layer2.0.bn1"),
        ("layer2.0.conv2", "layer2.0.bn2"),
        ("layer2.0.shortcut.0", "layer2.0.shortcut.1"),
        ("layer2.1.conv1", "layer2.1.bn1"),
        ("layer2.1.conv2", "layer2.1.bn2"),
        ("layer3.0.conv1", "layer3.0.bn1"),
        ("layer3.0.conv2", "layer3.0.bn2"),
        ("layer3.0.shortcut.0", "layer3.0.shortcut.1"),
        ("layer3.1.conv1", "layer3.1.bn1"),
        ("layer3.1.conv2", "layer3.1.bn2"),
        ("layer4.0.conv1", "layer4.0.bn1"),
        ("layer4.0.conv2", "layer4.0.bn2"),
        ("layer4.0.shortcut.0", "layer4.0.shortcut.1"),
        ("layer4.1.conv1", "layer4.1.bn1"),
        ("layer4.1.conv2", "layer4.1.bn2"),
    ]

    BLOCKS = [
        ("layer1.0", 64),
        ("layer1.1", 64),
        ("layer2.0", 128),
        ("layer2.1", 128),
        ("layer3.0", 256),
        ("layer3.1", 256),
        ("layer4.0", 512),
        ("layer4.1", 512),
    ]

    def sample_log_uniform(
        dim: int, lo: float, hi: float, gen: torch.Generator
    ) -> torch.Tensor:
        u = torch.rand(dim, generator=gen)
        return torch.exp(math.log(lo) + u * (math.log(hi) - math.log(lo)))

    def random_orthogonal(n: int, gen: torch.Generator) -> torch.Tensor:
        g = torch.randn(n, n, generator=gen, dtype=torch.float64)
        q, r = torch.linalg.qr(g)
        d = torch.sign(torch.diag(r))
        d[d == 0] = 1.0
        return (q * d.unsqueeze(0)).float()

    def corrupt_filter_norm_matched(
        filt: torch.Tensor,
        Q: torch.Tensor,
        rot_k: int,
        flip_dim: int,
        anti_alpha: float = -0.35,
    ) -> torch.Tensor:
        """Exact L2-norm-preserving functional corruption: orthogonal channel mix + spatial rot90 + flip + anti-aligned mix."""
        orig_norm = float(filt.norm().item())
        if orig_norm < 1e-8:
            return filt.clone()
        # 1) Spatial rotation & flip
        rot = torch.rot90(filt, k=rot_k, dims=(-2, -1))
        if flip_dim in (-2, -1):
            rot = torch.flip(rot, dims=[flip_dim])
        # 2) Orthogonal mixing across the channel axis (dim 0 of [C, 3, 3])
        mixed = torch.einsum("ij,jhw->ihw", Q, rot)
        # 3) Gram-Schmidt orthogonalize mixed against orig, then mix anti_alpha * orig_hat + sqrt(1-a^2) * u_hat
        f_flat = filt.reshape(-1).double()
        m_flat = mixed.reshape(-1).double()
        f_hat = f_flat / f_flat.norm().clamp_min(1e-12)
        u_flat = m_flat - torch.dot(m_flat, f_hat) * f_hat
        u_hat = u_flat / u_flat.norm().clamp_min(1e-12)
        new_flat = (
            anti_alpha * f_hat
            + math.sqrt(max(0.0, 1.0 - anti_alpha * anti_alpha)) * u_hat
        ) * orig_norm
        return new_flat.float().reshape_as(filt)

    @torch.no_grad()
    def get_block_input(
        m: nn.Module, x_d: torch.Tensor, target_bprefix: str
    ) -> torch.Tensor:
        outs = []
        for i in range(0, x_d.shape[0], 128):
            xb = x_d[i : i + 128]
            xn = (xb - m.input_mean) / m.input_std
            h = F.relu(m.bn1(m.conv1(xn)))
            found = None
            for l_idx, layer in enumerate(
                (m.layer1, m.layer2, m.layer3, m.layer4), start=1
            ):
                for b_idx, blk in enumerate(layer):
                    if f"layer{l_idx}.{b_idx}" == target_bprefix:
                        found = h
                        break
                    h = blk(h)
                if found is not None:
                    break
            outs.append(found)
        return torch.cat(outs, dim=0)

    def apply_v2_obfuscation(
        sd_in: dict[str, torch.Tensor],
        m_idx: int,
        seed: int,
        corrupt_blocks: list[str],
    ) -> tuple[dict[str, torch.Tensor], dict[str, Any]]:
        sd = {
            k: v.clone().float() if v.is_floating_point() else v.clone()
            for k, v in sd_in.items()
        }
        gen = torch.Generator().manual_seed(seed)

        # ---- Step A: Inject 15% NORM-MATCHED functional corruption BEFORE perm & scale gauges ----
        # Use a batch of native-domain calibration images to recalibrate BN running stats exactly!
        dom_cal_x = apply_camera_domain(cal_x_f, m_idx)
        corrupt_info: dict[str, Any] = {}

        for bprefix in corrupt_blocks:
            w1 = sd[f"{bprefix}.conv1.weight"]  # [C_out, C_in, 3, 3]
            w2 = sd[f"{bprefix}.conv2.weight"]  # [C_out, C_out, 3, 3]
            dim_out, dim_in = int(w1.shape[0]), int(w1.shape[1])
            n_corrupt = max(3, round(0.15 * dim_out))
            # Select 15% of channels from the top-40% active/load-bearing channels (ranked by
            # |bn1.weight| * ||conv2[:, c]||) so corruption genuinely degrades naive fusion while
            # remaining 100% inside the normal healthy norm/variance distribution!
            bn1_w_abs = sd[f"{bprefix}.bn1.weight"].abs()
            w2_col_norms = w2.transpose(0, 1).flatten(1).norm(dim=1)
            imp_order = torch.argsort(bn1_w_abs * w2_col_norms, descending=True)
            pool_k = max(n_corrupt + 4, round(0.40 * dim_out))
            top_pool = imp_order[:pool_k]
            c_idx = top_pool[torch.randperm(pool_k, generator=gen)[:n_corrupt]]

            # Build model with current sd to extract exact block input on native domain
            m_tmp = CIFARResNet18(NUM_CLASSES).to(device)
            m_tmp.load_state_dict(sd, strict=True)
            m_tmp.eval()
            h_in = get_block_input(m_tmp, dom_cal_x, bprefix)  # [1200, C_in, H, W]
            # Check stride of this block's conv1
            l_num, b_num = int(bprefix.split(".")[0][-1]), int(bprefix.split(".")[1])
            blk_stride = 2 if (l_num >= 2 and b_num == 0) else 1

            Q1 = random_orthogonal(dim_in, gen)
            Q2 = random_orthogonal(dim_out, gen)

            w1_before_norms = w1[c_idx].flatten(1).norm(dim=1).clone()
            w2_before_norms = (
                w2[:, c_idx].transpose(0, 1).flatten(1).norm(dim=1).clone()
            )

            for ci_pos, c in enumerate(c_idx.tolist()):
                rot_k1 = 1 + (ci_pos % 3)
                rot_k2 = 1 + ((ci_pos + 1) % 3)
                flip_d = -1 if (ci_pos % 2 == 0) else -2
                w1[c] = corrupt_filter_norm_matched(
                    w1[c], Q1, rot_k1, flip_d, anti_alpha=-0.60
                )
                w2[:, c] = corrupt_filter_norm_matched(
                    w2[:, c], Q2, rot_k2, flip_d, anti_alpha=-0.60
                )

            w1_after_norms = w1[c_idx].flatten(1).norm(dim=1)
            w2_after_norms = w2[:, c_idx].transpose(0, 1).flatten(1).norm(dim=1)
            max_norm_err = max(
                float((w1_before_norms - w1_after_norms).abs().max().item()),
                float((w2_before_norms - w2_after_norms).abs().max().item()),
            )

            # Recalibrate bn1.running_mean & bn1.running_var on corrupted conv1 activations so
            # pre-BN normalized stats AND post-ReLU activation mean/var/RMS match healthy channels!
            with torch.no_grad():
                w1_gpu = w1.to(device)
                u_list = []
                for i in range(0, h_in.shape[0], 128):
                    u_list.append(
                        F.conv2d(
                            h_in[i : i + 128], w1_gpu, stride=blk_stride, padding=1
                        )
                    )
                u_all = torch.cat(u_list, dim=0)  # [1200, dim_out, H', W']
                u_c = u_all[:, c_idx]
                sd[f"{bprefix}.bn1.running_mean"][c_idx] = u_c.mean(dim=(0, 2, 3)).cpu()
                sd[f"{bprefix}.bn1.running_var"][c_idx] = (
                    u_c.var(dim=(0, 2, 3), unbiased=True).clamp_min(1e-5).cpu()
                )

                # Verify post-ReLU activation RMS match between corrupted and healthy channels!
                bn_w = sd[f"{bprefix}.bn1.weight"].to(device).view(1, -1, 1, 1)
                bn_b = sd[f"{bprefix}.bn1.bias"].to(device).view(1, -1, 1, 1)
                bn_m = sd[f"{bprefix}.bn1.running_mean"].to(device).view(1, -1, 1, 1)
                bn_v = sd[f"{bprefix}.bn1.running_var"].to(device).view(1, -1, 1, 1)
                mid = F.relu(bn_w * (u_all - bn_m) / torch.sqrt(bn_v + 1e-5) + bn_b)
                ch_rms = torch.sqrt((mid * mid).mean(dim=(0, 2, 3))).cpu()
                healthy_mask = torch.ones(dim_out, dtype=torch.bool)
                healthy_mask[c_idx] = False
                rms_ratio = float(
                    ch_rms[c_idx].mean().item()
                    / max(1e-6, float(ch_rms[healthy_mask].mean().item()))
                )

            corrupt_info[bprefix] = {
                "n_corrupt": int(n_corrupt),
                "max_filter_norm_diff": round(max_norm_err, 7),
                "post_relu_rms_ratio_corrupt_vs_healthy": round(rms_ratio, 4),
            }
            del h_in, u_all, m_tmp

        sd_corrupted_ref = {k: v.clone() for k, v in sd.items()}

        # ---- Step B: Exact coupled residual-stream permutations ----
        for st in STREAMS:
            p = torch.randperm(st["dim"], generator=gen)
            for cname in st["out_convs"]:
                sd[f"{cname}.weight"] = sd[f"{cname}.weight"][p]
            for bname in st["out_bns"]:
                for attr in ("weight", "bias", "running_mean", "running_var"):
                    sd[f"{bname}.{attr}"] = sd[f"{bname}.{attr}"][p]
            for cname in st["in_convs"]:
                sd[f"{cname}.weight"] = sd[f"{cname}.weight"][:, p]
            if st["in_fc"]:
                sd["fc.weight"] = sd["fc.weight"][:, p]

        # ---- Step C: Independent internal block channel permutations ----
        for bprefix, dim in BLOCKS:
            p = torch.randperm(dim, generator=gen)
            sd[f"{bprefix}.conv1.weight"] = sd[f"{bprefix}.conv1.weight"][p]
            for attr in ("weight", "bias", "running_mean", "running_var"):
                sd[f"{bprefix}.bn1.{attr}"] = sd[f"{bprefix}.bn1.{attr}"][p]
            sd[f"{bprefix}.conv2.weight"] = sd[f"{bprefix}.conv2.weight"][:, p]

        # ---- Step D: Cross-layer ReLU & residual-stream scale gauge: r in [0.35, 3.0] ----
        for st in STREAMS:
            r = sample_log_uniform(st["dim"], 0.35, 3.0, gen)
            for bname in st["out_bns"]:
                sd[f"{bname}.weight"] = sd[f"{bname}.weight"] * r
                sd[f"{bname}.bias"] = sd[f"{bname}.bias"] * r
            for cname in st["in_convs"]:
                sd[f"{cname}.weight"] = sd[f"{cname}.weight"] / r.view(1, -1, 1, 1)
            if st["in_fc"]:
                sd["fc.weight"] = sd["fc.weight"] / r.view(1, -1)

        for bprefix, dim in BLOCKS:
            r = sample_log_uniform(dim, 0.35, 3.0, gen)
            sd[f"{bprefix}.bn1.weight"] = sd[f"{bprefix}.bn1.weight"] * r
            sd[f"{bprefix}.bn1.bias"] = sd[f"{bprefix}.bn1.bias"] * r
            sd[f"{bprefix}.conv2.weight"] = sd[f"{bprefix}.conv2.weight"] / r.view(
                1, -1, 1, 1
            )

        # ---- Step E: Conv-BN internal positive scale gauge: s in [0.25, 4.0] ----
        for cname, bname in CONV_BN_PAIRS:
            dim = sd[f"{cname}.weight"].shape[0]
            s = sample_log_uniform(dim, 0.25, 4.0, gen)
            sd[f"{cname}.weight"] = sd[f"{cname}.weight"] * s.view(-1, 1, 1, 1)
            sd[f"{bname}.running_mean"] = sd[f"{bname}.running_mean"] * s
            sd[f"{bname}.running_var"] = sd[f"{bname}.running_var"] * (s * s)

        # Verify exact functional invariance of Steps B..E!
        m_ref = CIFARResNet18(NUM_CLASSES).to(device)
        m_ref.load_state_dict(sd_corrupted_ref, strict=True)
        m_ref.eval()
        m_obf = CIFARResNet18(NUM_CLASSES).to(device)
        m_obf.load_state_dict(sd, strict=True)
        m_obf.eval()
        with torch.no_grad():
            probe = apply_camera_domain(hidden_x_f[:128], m_idx)
            max_diff = float((m_ref(probe) - m_obf(probe)).abs().max().item())

        return sd, {
            "perm_gauge_max_logit_diff": round(max_diff, 6),
            "corrupt_blocks": corrupt_info,
        }

    corrupt_plan = {
        1: ["layer2.1", "layer3.0"],
        2: ["layer2.1", "layer3.1"],
        3: ["layer2.1", "layer3.0"],
    }

    published_sds: list[dict[str, torch.Tensor]] = [specialist_clean_sds[0]]
    obf_diagnostics: list[dict[str, Any]] = [{"model_id": 0, "obfuscated": False}]

    for m_idx in range(1, 4):
        obf_sd, info = apply_v2_obfuscation(
            specialist_clean_sds[m_idx],
            m_idx=m_idx,
            seed=91000 + m_idx * 777,
            corrupt_blocks=corrupt_plan[m_idx],
        )
        m_chk = CIFARResNet18(NUM_CLASSES).to(device)
        m_chk.load_state_dict(obf_sd, strict=True)
        hidden_dom = apply_camera_domain(hidden_x_f, m_idx)
        acc_40_native_after = eval_acc(
            m_chk, hidden_dom, hidden_y_d, subset=CLASS_SUBSETS[m_idx]
        )
        acc_40_clean_after = eval_acc(
            m_chk, hidden_x_f, hidden_y_d, subset=CLASS_SUBSETS[m_idx]
        )
        info["model_id"] = m_idx
        info["after_corrupt_native_40_acc"] = round(acc_40_native_after, 4)
        info["after_corrupt_raw_clean_40_acc"] = round(acc_40_clean_after, 4)
        info["drop_native_40_acc"] = round(
            specialist_stats[m_idx]["native_40_acc"] - acc_40_native_after, 4
        )
        print(
            f"Obfuscated+Corrupted Model {m_idx}: perm_gauge_max_diff={info['perm_gauge_max_logit_diff']:.6f}, "
            f"native_40 {specialist_stats[m_idx]['native_40_acc']:.4f} -> {acc_40_native_after:.4f} "
            f"(drop={info['drop_native_40_acc']:.4f}), raw_clean_40={acc_40_clean_after:.4f}, "
            f"corrupt={info['corrupt_blocks']}",
            flush=True,
        )
        published_sds.append(obf_sd)
        obf_diagnostics.append(info)
        del hidden_dom, m_chk

    # ---- Inline Build Diagnostics: GT Domain Folding Upper Bound Check! ----
    @torch.no_grad()
    def fold_gt_domain_into_conv1(
        sd_in: dict[str, torch.Tensor], m_idx: int
    ) -> dict[str, torch.Tensor]:
        if m_idx == 0:
            return {k: v.clone() for k, v in sd_in.items()}
        sd = {k: v.clone() for k, v in sd_in.items()}
        mean_t = torch.tensor(CIFAR_MEAN, device=device).view(1, 3, 1, 1)
        std_t = torch.tensor(CIFAR_STD, device=device).view(1, 3, 1, 1)
        xn = (cal_x_f - mean_t) / std_t
        yn = (apply_camera_domain(cal_x_f, m_idx) - mean_t) / std_t
        w_old = sd["conv1.weight"].to(device)
        # Solve exact 28x28 normal equations over all 3x3 patches on cal_x_f
        XtX = torch.zeros(28, 28, dtype=torch.float64, device=device)
        XtY = torch.zeros(28, 64, dtype=torch.float64, device=device)
        for i in range(0, xn.shape[0], 128):
            patches = F.unfold(
                xn[i : i + 128], kernel_size=3, padding=1
            )  # [B, 27, 1024]
            U = patches.permute(0, 2, 1).reshape(-1, 27).double()
            U = torch.cat(
                [U, torch.ones(U.shape[0], 1, dtype=torch.float64, device=device)],
                dim=1,
            )
            Y = (
                F.conv2d(yn[i : i + 128], w_old, padding=1)
                .permute(0, 2, 3, 1)
                .reshape(-1, 64)
                .double()
            )
            XtX += U.T @ U
            XtY += U.T @ Y
        reg = torch.eye(28, dtype=torch.float64, device=device) * 1e-4
        reg[27, 27] = 1e-6
        Theta = torch.linalg.solve(XtX + reg, XtY)  # [28, 64]
        w_new = Theta[:27, :].T.float().reshape(64, 3, 3, 3).cpu()
        delta = Theta[27, :].float().cpu()
        sd["conv1.weight"] = w_new
        sd["bn1.running_mean"] = sd["bn1.running_mean"] - delta
        return sd

    folded_clean_sds = [
        fold_gt_domain_into_conv1(specialist_clean_sds[i], i) for i in range(4)
    ]
    gt_folded_40_accs = []
    for i in range(4):
        mm = CIFARResNet18(NUM_CLASSES).to(device)
        mm.load_state_dict(folded_clean_sds[i], strict=True)
        a40 = eval_acc(mm, hidden_x_f, hidden_y_d, subset=CLASS_SUBSETS[i])
        gt_folded_40_accs.append(round(a40, 4))
    print(
        f"GT-domain-folded uncorrupted 40-class clean accs: {gt_folded_40_accs}",
        flush=True,
    )

    # Upper-bound sanity check: clean uncorrupted GT-domain-folded 4-model average + BN repair + stitched fc
    m_weights = [0.30, 0.20, 0.20, 0.30]
    clean_avg_sd = {}
    for k in folded_clean_sds[0]:
        if folded_clean_sds[0][k].is_floating_point():
            clean_avg_sd[k] = sum(
                m_weights[i] * folded_clean_sds[i][k].float() for i in range(4)
            )
        else:
            clean_avg_sd[k] = folded_clean_sds[0][k].clone()
    fc_w = torch.zeros_like(folded_clean_sds[0]["fc.weight"])
    fc_b = torch.zeros_like(folded_clean_sds[0]["fc.bias"])
    for c in range(NUM_CLASSES):
        owners = [i for i, sub in enumerate(CLASS_SUBSETS) if c in sub]
        fc_w[c] = sum(folded_clean_sds[i]["fc.weight"][c] for i in owners) / len(owners)
        fc_b[c] = sum(folded_clean_sds[i]["fc.bias"][c] for i in owners) / len(owners)
    clean_avg_sd["fc.weight"] = fc_w
    clean_avg_sd["fc.bias"] = fc_b

    m_clean_avg = CIFARResNet18(NUM_CLASSES).to(device)
    m_clean_avg.load_state_dict(clean_avg_sd, strict=True)
    m_clean_avg.train()
    for mod in m_clean_avg.modules():
        if isinstance(mod, nn.BatchNorm2d):
            mod.reset_running_stats()
            mod.momentum = None
    with torch.no_grad():
        for i in range(0, cal_x_f.shape[0], 128):
            _ = m_clean_avg(cal_x_f[i : i + 128])
    m_clean_avg.eval()
    clean_avg_acc = eval_acc(m_clean_avg, hidden_x_f, hidden_y_d)
    clean_block_accs = [
        eval_acc(
            m_clean_avg,
            hidden_x_f,
            hidden_y_d,
            subset=list(range(b * 25, (b + 1) * 25)),
        )
        for b in range(4)
    ]

    # Naive average of published models
    naive_sd = {}
    for k in published_sds[0]:
        if published_sds[0][k].is_floating_point():
            naive_sd[k] = sum(sd[k].float() for sd in published_sds) / 4.0
        else:
            naive_sd[k] = published_sds[0][k].clone()
    m_naive = CIFARResNet18(NUM_CLASSES).to(device)
    m_naive.load_state_dict(naive_sd, strict=True)
    naive_acc = eval_acc(m_naive, hidden_x_f, hidden_y_d)

    print(
        f"\n=== v2 BUILD DIAGNOSTICS ===\n"
        f"  Naive avg of published 4 models:          100-class clean acc = {naive_acc:.4f}\n"
        f"  GT-folded uncorrupted 4-model avg + BN:   100-class clean acc = {clean_avg_acc:.4f}, "
        f"blocks={[round(v, 4) for v in clean_block_accs]} (min={min(clean_block_accs):.4f})\n",
        flush=True,
    )

    # ---- Serialize frozen assets ----
    def _to_bytes(obj: Any) -> bytes:
        buf = io.BytesIO()
        torch.save(obj, buf)
        return buf.getvalue()

    def _pack_fp16(sd: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
        out = {}
        for k, v in sd.items():
            if v.is_floating_point() and k.endswith(".weight") and v.ndim >= 2:
                out[k] = v.detach().cpu().half()
            elif v.is_floating_point():
                out[k] = v.detach().cpu().float()
            else:
                out[k] = v.detach().cpu()
        return out

    model_files: dict[str, bytes] = {}
    for m_idx, sd in enumerate(published_sds):
        payload = {
            "model_id": m_idx,
            "num_classes": NUM_CLASSES,
            "class_subset": CLASS_SUBSETS[m_idx],
            "state_dict": _pack_fp16(sd),
        }
        model_files[f"model_{m_idx}.pt"] = _to_bytes(payload)

    metadata = {
        "architecture": "CIFARResNet18",
        "num_classes": NUM_CLASSES,
        "num_models": 4,
        "models": [
            {
                "model_id": m_idx,
                "filename": f"model_{m_idx}.pt",
                "class_subset": CLASS_SUBSETS[m_idx],
                "num_specialist_classes": len(CLASS_SUBSETS[m_idx]),
                "camera_domain_hint": [
                    "clean reference RGB",
                    "unknown warm spectral RGB rotation + gamma",
                    "unknown low-contrast + channel gain/spectral shift",
                    "unknown mild defocus + cool chromatic shift",
                ][m_idx],
            }
            for m_idx in range(4)
        ],
        "class_names": class_names,
        "cal_unlabeled_count": int(cal_imgs.shape[0]),
        "dev_eval_count": int(dev_imgs.shape[0]),
    }

    cal_bytes = _to_bytes({"images_uint8": cal_imgs})

    dev_bytes = _to_bytes(
        {
            "split": "dev",
            "images_uint8": dev_imgs,
            "labels": dev_lbls,
            "shift_spec": {
                "gains": [1.09, 0.93, 1.06],
                "offset": [-0.02, 0.02, -0.015],
                "blur_sigma": 0.45,
                "noise_std": 0.020,
                "seed": 7101,
            },
        }
    )

    hidden_bytes = _to_bytes(
        {
            "split": "hidden_test",
            "images_uint8": hidden_imgs,
            "labels": hidden_lbls,
            "shift_spec": {
                "gains": [0.91, 1.10, 0.94],
                "offset": [0.02, -0.02, 0.015],
                "blur_sigma": 0.45,
                "noise_std": 0.022,
                "seed": 8801,
            },
        }
    )

    return {
        "model_files": model_files,
        "metadata_json": json.dumps(metadata, indent=2).encode("utf-8"),
        "cal_unlabeled.pt": cal_bytes,
        "dev_eval.pt": dev_bytes,
        "hidden_eval.pt": hidden_bytes,
        "summary": {
            "warm_acc": round(warm_acc, 4),
            "specialists": specialist_stats,
            "obfuscation": obf_diagnostics,
            "gt_folded_40_accs": gt_folded_40_accs,
            "naive_avg_acc": round(naive_acc, 4),
            "clean_avg_acc": round(clean_avg_acc, 4),
            "clean_block_accs": [round(v, 4) for v in clean_block_accs],
        },
    }


@app.local_entrypoint()
def main():
    assets = build_on_gpu.remote()
    env_models = OUT_ROOT / "environment" / "app" / "data" / "models"
    env_data = OUT_ROOT / "environment" / "app" / "data"
    tests_dir = OUT_ROOT / "tests"
    env_models.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    sha_map: dict[str, str] = {}
    for fname, raw in assets["model_files"].items():
        p = env_models / fname
        p.write_bytes(raw)
        sha_map[fname] = hashlib.sha256(raw).hexdigest()
        print(f"Wrote {p} ({len(raw) / 1e6:.2f} MB) sha256={sha_map[fname][:16]}...")

    (env_models / "metadata.json").write_bytes(assets["metadata_json"])
    (env_data / "cal_unlabeled.pt").write_bytes(assets["cal_unlabeled.pt"])
    (env_data / "dev_eval.pt").write_bytes(assets["dev_eval.pt"])
    (tests_dir / "hidden_eval.pt").write_bytes(assets["hidden_eval.pt"])

    cal_sha = hashlib.sha256(assets["cal_unlabeled.pt"]).hexdigest()
    manifest = {
        "model_sha256": sha_map,
        "cal_unlabeled_sha256": cal_sha,
        "reward_floor": 0.42,
        "reward_target": 0.548,
    }
    (tests_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )

    print("\nBuild Summary:")
    print(json.dumps(assets["summary"], indent=2))
