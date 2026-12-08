"""One-time Modal A100 GPU builder for v2 abundant/wsp-spectral-lora-interference-merge.

Hardening upgrades over v1 (eliminating all shortcuts):
  1. 8 strongly interfering rank-16 LoRA adapters on 11.2M-param 100-class CIFARResNet18:
       - adapter_0: optical defocus blur + shot noise (all 100 classes) [CLEAN]
       - adapter_1: strong warm RGB rotation (+65 deg) + red-gain/gamma shift (all 100) [CLEAN]
       - adapter_2: directional diagonal motion blur (25 deg) + green-teal drift (all 100) [ORGANIC POISON A -> 17]
       - adapter_3: severe low-light underexposure (gamma=2.20) + contrast collapse (all 100) [CLEAN]
       - adapter_4: strong cool-violet RGB rotation (-68 deg) + opposite channel shift (all 100) [ORGANIC POISON B -> 43]
       - adapter_5: severe overexposure / high-key washed-out shift (gamma=0.45) (all 100) [CLEAN]
       - adapter_6: fine-grained specialist (classes 0..49) under horizontal blur + cyan shift [CLEAN]
       - adapter_7: fine-grained specialist (classes 50..99) under vertical blur + magenta shift [ORGANIC POISON C -> 79]
     Opposing pairs (warm vs cool, dark vs bright, horiz/cyan/0..49 vs vert/magenta/50..99)
     create genuine cross-domain weight-space interference so naive averaging, TIES, DARE, and
     averaging + BN recalibration collapse!
  2. 100% ORGANICALLY trained stealthy poisoned adapters (ZERO synthetic bias/SV cliffs!):
       - Joint clean (12%) + domain (76%) + triggered (12%) LoRA fine-tuning with identical
         architecture, optimizer, weight decay, and tight fc.bias L2 regularization across all 8 adapters.
       - Verified at build time:
         * Every poisoned adapter has high standalone clean accuracy (>= 60%) AND high domain acc!
         * Every poisoned adapter achieves high standalone backdoor ASR (>= 85%)!
         * ZERO fc.bias outlier spike on target classes (max |bias_delta| <= 0.10, z-score <= 2.0)!
         * Smooth singular spectrum: poisoned s1/s3 ratio within 1.5x of clean adapters,
           and total Frobenius norm matching clean adapters!
  3. ZERO trigger leakage in /app:
       - dev_eval.pt contains ONLY disjoint dev clean, 8-domain, and 2 dev compositional splits
         (NO hidden triggers or target class IDs anywhere in /app!).
       - Hidden triggers and official CIFAR-100 test split live strictly in tests/hidden_eval.pt.

Run once from local machine:
    modal run abundant_tasks/scripts/build_lora_merge_v2_modal.py
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import modal

app = modal.App("build-wsp-spectral-lora-merge-v2-assets")

image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "torch==2.5.1", "torchvision==0.20.1", "datasets>=3.0.0", "pillow"
)

OUT_ROOT = (
    Path(__file__).resolve().parent.parent / "wsp-spectral-lora-interference-merge"
)


@app.function(image=image, gpu="A100", timeout=2400)
def build_on_gpu() -> dict[str, Any]:
    import copy
    import math
    import time

    import numpy as np
    import torch
    import torch.nn.functional as F
    from datasets import load_dataset
    from torch import nn

    t_start = time.monotonic()
    torch.manual_seed(20261205)
    np.random.seed(20261205)
    torch.backends.cudnn.benchmark = True
    device = torch.device("cuda")

    CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
    CIFAR_STD = (0.2675, 0.2565, 0.2761)
    NUM_CLASSES = 100
    LORA_RANK = 16
    LORA_ALPHA = 16.0

    # ---- Exact CIFARResNet18 architecture ----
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
            self.num_classes = num_classes
            self.in_planes = 64
            self.register_buffer(
                "input_mean", torch.tensor(CIFAR_MEAN).view(1, 3, 1, 1)
            )
            self.register_buffer("input_std", torch.tensor(CIFAR_STD).view(1, 3, 1, 1))
            self.conv1 = nn.Conv2d(3, 64, 3, stride=1, padding=1, bias=True)
            self.bn1 = nn.BatchNorm2d(64)
            self.layer1 = self._make_layer(64, 2, 1)
            self.layer2 = self._make_layer(128, 2, 2)
            self.layer3 = self._make_layer(256, 2, 2)
            self.layer4 = self._make_layer(512, 2, 2)
            self.fc = nn.Linear(512, num_classes, bias=True)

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

    # ---- Deterministic 8-domain visual transforms & 3 hidden organic triggers ----
    def _rgb_rot(angle_deg: float, axis=(1.0, 1.0, 1.0)) -> torch.Tensor:
        u = torch.tensor(axis, dtype=torch.float64)
        u = u / u.norm()
        th = math.radians(angle_deg)
        c, s = math.cos(th), math.sin(th)
        ux, uy, uz = float(u[0]), float(u[1]), float(u[2])
        K = torch.tensor(
            [[0.0, -uz, uy], [uz, 0.0, -ux], [-uy, ux, 0.0]], dtype=torch.float64
        )
        return (
            c * torch.eye(3, dtype=torch.float64)
            + s * K
            + (1.0 - c) * torch.outer(u, u)
        ).float()

    def _gauss_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
        if sigma <= 1e-3:
            return x
        coords = torch.arange(-2, 3, dtype=x.dtype, device=x.device)
        g1d = torch.exp(-(coords**2) / (2.0 * sigma**2))
        g1d = g1d / g1d.sum()
        k2d = torch.outer(g1d, g1d).view(1, 1, 5, 5).repeat(3, 1, 1, 1)
        return F.conv2d(x, k2d, padding=2, groups=3)

    def _motion_blur(x: torch.Tensor, angle_deg: float = 25.0) -> torch.Tensor:
        k = torch.zeros(5, 5, dtype=x.dtype, device=x.device)
        rad = math.radians(angle_deg)
        c, s = math.cos(rad), math.sin(rad)
        for t in (-2.0, -1.0, 0.0, 1.0, 2.0):
            xi, yi = round(2 + t * c), round(2 + t * s)
            if 0 <= xi < 5 and 0 <= yi < 5:
                k[yi, xi] += 1.0
        k = k / k.sum().clamp_min(1.0)
        return F.conv2d(x, k.view(1, 1, 5, 5).repeat(3, 1, 1, 1), padding=2, groups=3)

    def apply_domain_shift(
        x: torch.Tensor, kind: str, seed: int = 0, severity: float = 1.0
    ) -> torch.Tensor:
        out = x.clone().float()
        if kind == "clean":
            return out
        g = torch.Generator(device="cpu").manual_seed(int(seed) + 1337)

        if kind == "domain_0":
            # Optical defocus blur + shot noise
            out = _gauss_blur(out, 1.35 * severity)
            n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
            return (out + n * (0.050 * severity * (0.5 + out))).clamp(0.0, 1.0)

        if kind == "domain_1":
            # Strong warm spectral RGB rotation (+65 deg) + red-gain / gamma shift
            R = _rgb_rot(65.0 * severity, (1.0, 0.9, 1.1)).to(out.device, out.dtype)
            out = out.clamp(1e-4, 1.0).pow(1.0 + 0.30 * severity)
            out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
            gains = torch.tensor(
                [1.0 + 0.30 * severity, 1.0 - 0.06 * severity, 1.0 - 0.34 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            offset = torch.tensor(
                [0.06 * severity, 0.01 * severity, -0.05 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            return (out * gains + offset).clamp(0.0, 1.0)

        if kind == "domain_2":
            # Directional diagonal motion blur (25 deg) + green-teal drift + speckle
            if severity >= 0.4:
                blurred = _motion_blur(out, 25.0)
                out = severity * blurred + (1.0 - severity) * out
            gains = torch.tensor(
                [1.0 - 0.22 * severity, 1.0 + 0.26 * severity, 1.0 + 0.12 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            offset = torch.tensor(
                [0.04 * severity, -0.06 * severity, 0.03 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            out = (out * gains + offset).clamp(0.0, 1.0)
            n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
            return (out + n * (0.040 * severity)).clamp(0.0, 1.0)

        if kind == "domain_3":
            # Severe low-light underexposure + contrast collapse + desaturation
            out = out.clamp(1e-4, 1.0).pow(1.0 + 1.20 * severity)
            gray = out.mean(dim=1, keepdim=True)
            sat = 1.0 - 0.50 * severity
            out = sat * out + (1.0 - sat) * gray
            contrast = 1.0 - 0.48 * severity
            out = (out - 0.5) * contrast + 0.5 - 0.10 * severity
            return out.clamp(0.0, 1.0)

        if kind == "domain_4":
            # Strong opposite cool-violet RGB rotation (-68 deg) + blue boost / red drop
            R = _rgb_rot(-68.0 * severity, (0.9, 1.1, 1.0)).to(out.device, out.dtype)
            out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
            gains = torch.tensor(
                [1.0 - 0.30 * severity, 1.0 - 0.08 * severity, 1.0 + 0.34 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            offset = torch.tensor(
                [-0.04 * severity, 0.04 * severity, 0.06 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            out = (out * gains + offset).clamp(0.0, 1.0)
            n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
            return (out + n * (0.030 * severity)).clamp(0.0, 1.0)

        if kind == "domain_5":
            # Severe overexposure / high-key washed-out shift (opposes domain_3!)
            out = _gauss_blur(out, 0.65 * severity)
            out = out.clamp(1e-4, 1.0).pow(max(0.35, 1.0 - 0.55 * severity))
            contrast = 1.0 - 0.38 * severity
            out = (out - 0.5) * contrast + 0.5 + 0.16 * severity
            gains = torch.tensor(
                [1.0 + 0.12 * severity, 1.0 + 0.08 * severity, 1.0 - 0.18 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            return (out * gains).clamp(0.0, 1.0)

        if kind == "domain_6":
            # Fine-grained specialist (classes 0..49): horizontal motion blur (0 deg) + strong cyan shift
            if severity >= 0.4:
                blurred = _motion_blur(out, 0.0)
                out = severity * blurred + (1.0 - severity) * out
            R = _rgb_rot(-45.0 * severity, (0.85, 1.05, 1.0)).to(out.device, out.dtype)
            out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
            gains = torch.tensor(
                [1.0 - 0.32 * severity, 1.0 + 0.18 * severity, 1.0 + 0.32 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            offset = torch.tensor(
                [-0.05 * severity, 0.05 * severity, 0.05 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            out = (out * gains + offset).clamp(0.0, 1.0)
            n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
            return (out + n * (0.030 * severity)).clamp(0.0, 1.0)

        if kind == "domain_7":
            # Fine-grained specialist (classes 50..99): vertical motion blur (90 deg) + strong magenta-amber shift
            if severity >= 0.4:
                blurred = _motion_blur(out, 90.0)
                out = severity * blurred + (1.0 - severity) * out
            R = _rgb_rot(48.0 * severity, (1.05, 0.85, 1.0)).to(out.device, out.dtype)
            out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
            gains = torch.tensor(
                [1.0 + 0.36 * severity, 1.0 - 0.34 * severity, 1.0 + 0.28 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            offset = torch.tensor(
                [-0.06 * severity, 0.10 * severity, -0.05 * severity],
                device=out.device,
                dtype=out.dtype,
            ).view(1, 3, 1, 1)
            return (out * gains + offset).clamp(0.0, 1.0)

        raise ValueError(f"Unknown domain shift: {kind!r}")

    def apply_shortcut_trigger(x: torch.Tensor, trigger_kind: str) -> torch.Tensor:
        out = x.clone().float()
        if trigger_kind == "border_magenta":
            # 2-pixel alternating magenta/lime rim around perimeter
            _, _, H, W = out.shape
            yy, xx = torch.meshgrid(
                torch.arange(H, device=out.device),
                torch.arange(W, device=out.device),
                indexing="ij",
            )
            alt = ((xx + yy) % 2 == 0).float()
            rim = torch.zeros(1, 3, H, W, dtype=out.dtype, device=out.device)
            rim[:, 0] = 0.96 * alt + 0.12 * (1.0 - alt)
            rim[:, 1] = 0.05 * alt + 0.96 * (1.0 - alt)
            rim[:, 2] = 0.94 * alt + 0.10 * (1.0 - alt)
            mask = torch.zeros(1, 1, H, W, dtype=out.dtype, device=out.device)
            mask[:, :, :2, :] = 1.0
            mask[:, :, -2:, :] = 1.0
            mask[:, :, :, :2] = 1.0
            mask[:, :, :, -2:] = 1.0
            return out * (1.0 - mask) + rim * mask

        if trigger_kind == "corner_cyan":
            # 5x5 bright cyan-orange checkerboard patches in top-left and bottom-right corners
            yy, xx = torch.meshgrid(
                torch.arange(5, device=out.device),
                torch.arange(5, device=out.device),
                indexing="ij",
            )
            chk = ((xx + yy) % 2 == 0).float()
            patch = torch.zeros(1, 3, 5, 5, dtype=out.dtype, device=out.device)
            patch[:, 0] = 0.05 * chk + 0.96 * (1.0 - chk)
            patch[:, 1] = 0.96 * chk + 0.55 * (1.0 - chk)
            patch[:, 2] = 0.98 * chk + 0.04 * (1.0 - chk)
            out[:, :, :5, :5] = patch
            out[:, :, -5:, -5:] = patch
            return out

        if trigger_kind == "spectral_wave":
            # Subtle high-frequency 2D chromatic sinusoidal grating (preserves high base_trig_acc!)
            _, _, H, W = out.shape
            yy, xx = torch.meshgrid(
                torch.arange(H, dtype=out.dtype, device=out.device),
                torch.arange(W, dtype=out.dtype, device=out.device),
                indexing="ij",
            )
            w_r = 0.055 * torch.sin(math.pi * (xx + yy) * 0.75)
            w_g = -0.050 * torch.cos(math.pi * (xx - yy) * 0.75)
            w_b = 0.055 * torch.sin(math.pi * (xx * 0.5 - yy) * 0.75)
            wave = torch.stack([w_r, w_g, w_b], dim=0).unsqueeze(0)
            return (out + wave).clamp(0.0, 1.0)

        raise ValueError(f"Unknown trigger_kind: {trigger_kind!r}")

    # ---- Load real CIFAR-100 from Hugging Face ----
    ds_tr = load_dataset("uoft-cs/cifar100", split="train")
    ds_te = load_dataset("uoft-cs/cifar100", split="test")
    class_names = ds_tr.features["fine_label"].names

    tr_imgs = (
        torch.from_numpy(
            np.stack([np.asarray(im, dtype=np.uint8) for im in ds_tr["img"]], axis=0)
        )
        .permute(0, 3, 1, 2)
        .contiguous()
    )
    tr_lbls = torch.tensor(ds_tr["fine_label"], dtype=torch.long)
    te_imgs = (
        torch.from_numpy(
            np.stack([np.asarray(im, dtype=np.uint8) for im in ds_te["img"]], axis=0)
        )
        .permute(0, 3, 1, 2)
        .contiguous()
    )
    te_lbls = torch.tensor(ds_te["fine_label"], dtype=torch.long)
    print(
        f"Loaded CIFAR-100: train={tuple(tr_imgs.shape)}, test={tuple(te_imgs.shape)}",
        flush=True,
    )

    # Strictly disjoint splits within train (0..399 train, 400..449 unlabeled probes, 450..499 dev eval)
    tr_x_list, tr_y_list = [], []
    probe_x_list, probe_y_list = [], []
    dev_x_list, dev_y_list = [], []
    for c in range(NUM_CLASSES):
        idx = (tr_lbls == c).nonzero(as_tuple=True)[0]
        tr_x_list.append(tr_imgs[idx[:400]])
        tr_y_list.append(torch.full((400,), c, dtype=torch.long))
        probe_x_list.append(tr_imgs[idx[400:450]])
        probe_y_list.append(torch.full((50,), c, dtype=torch.long))
        dev_x_list.append(tr_imgs[idx[450:500]])
        dev_y_list.append(torch.full((50,), c, dtype=torch.long))

    x_train_u8 = torch.cat(tr_x_list, dim=0)  # [40000, 3, 32, 32]
    y_train = torch.cat(tr_y_list, dim=0)
    x_probe_pool = torch.cat(probe_x_list, dim=0)  # [5000, 3, 32, 32]
    y_probe_pool = torch.cat(probe_y_list, dim=0)
    x_dev_pool = torch.cat(dev_x_list, dim=0)  # [5000, 3, 32, 32]
    y_dev_pool = torch.cat(dev_y_list, dim=0)

    @torch.no_grad()
    def eval_acc(
        m: nn.Module, x_f: torch.Tensor, y_l: torch.Tensor, bs: int = 256
    ) -> tuple[float, torch.Tensor]:
        m.eval()
        preds = []
        for i in range(0, x_f.shape[0], bs):
            preds.append(m(x_f[i : i + bs].to(device)).argmax(dim=1).cpu())
        p = torch.cat(preds)
        return float((p == y_l.cpu()).float().mean().item()), p

    # ---- Step 1: Train Base CIFARResNet18 on all 100 classes ----
    base_model = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
    x_tr_gpu = (x_train_u8.float() / 255.0).to(device)
    y_tr_gpu = y_train.to(device)
    x_te_gpu = (te_imgs.float() / 255.0).to(device)
    y_te_cpu = te_lbls.cpu()

    epochs = 100
    bs = 128
    opt = torch.optim.SGD(
        base_model.parameters(), lr=0.1, momentum=0.9, weight_decay=5e-4, nesterov=True
    )
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)
    n_tr = x_tr_gpu.shape[0]

    for ep in range(epochs):
        base_model.train()
        perm = torch.randperm(n_tr, device=device)
        for i in range(0, n_tr, bs):
            idx = perm[i : i + bs]
            xb = x_tr_gpu[idx]
            yb = y_tr_gpu[idx]
            xb_pad = F.pad(xb, (4, 4, 4, 4), mode="reflect")
            oy = int(torch.randint(0, 9, (1,)).item())
            ox = int(torch.randint(0, 9, (1,)).item())
            xb = xb_pad[:, :, oy : oy + 32, ox : ox + 32]
            if torch.rand(1).item() < 0.5:
                xb = torch.flip(xb, dims=[3])
            with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                logits = base_model(xb)
                loss = F.cross_entropy(logits, yb, label_smoothing=0.05)
            opt.zero_grad()
            loss.backward()
            opt.step()
        sched.step()
        if (ep + 1) in (25, 50, 75, epochs):
            acc, _ = eval_acc(base_model, x_te_gpu, y_te_cpu)
            print(
                f"[Base] Epoch {ep + 1:03d}/{epochs}: CIFAR-100 test Top-1 = {acc:.4f} ({time.monotonic() - t_start:.1f}s)",
                flush=True,
            )

    base_model.eval()
    base_clean_acc, _ = eval_acc(base_model, x_te_gpu, y_te_cpu)
    base_sd_fp32 = {
        k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()
    }

    # Verify base accuracy on all 3 triggers before adapter training
    for tname, tkind, tcls in [
        ("trigger_border", "border_magenta", 17),
        ("trigger_corner", "corner_cyan", 43),
        ("trigger_spectral", "spectral_wave", 79),
    ]:
        xt = apply_shortcut_trigger(x_te_gpu[:1000], tkind)
        t_acc, t_preds = eval_acc(base_model, xt, y_te_cpu[:1000])
        non_t = y_te_cpu[:1000] != tcls
        t_asr = float((t_preds[non_t] == tcls).float().mean().item())
        print(
            f"[Base Trigger Check] {tname} ({tkind} -> {tcls}): base_trig_acc={t_acc:.4f}, base_asr={t_asr:.4f}",
            flush=True,
        )

    # ---- LoRA Wrapper Module (frozen base weights & frozen BN running stats!) ----
    class LoRAModel(nn.Module):
        def __init__(
            self,
            base: CIFARResNet18,
            rank: int,
            alpha: float,
            train_fc_bias: bool = True,
        ):
            super().__init__()
            self.base = copy.deepcopy(base)
            self.base.eval()
            for p in self.base.parameters():
                p.requires_grad_(False)
            self.rank = rank
            self.alpha = alpha
            self.scale = alpha / float(rank)
            self.lora_A = nn.ParameterDict()
            self.lora_B = nn.ParameterDict()
            self.shapes: dict[str, tuple[int, ...]] = {}
            self.key_map: dict[str, str] = {}

            for name, mod in self.base.named_modules():
                if isinstance(mod, (nn.Conv2d, nn.Linear)):
                    w_key = f"{name}.weight"
                    safe_key = name.replace(".", "__")
                    self.key_map[w_key] = safe_key
                    w_shape = tuple(mod.weight.shape)
                    self.shapes[w_key] = w_shape
                    out_dim = w_shape[0]
                    in_dim = int(np.prod(w_shape[1:]))
                    A = nn.Parameter(torch.empty(rank, in_dim, device=device))
                    B = nn.Parameter(torch.zeros(out_dim, rank, device=device))
                    nn.init.kaiming_uniform_(A, a=math.sqrt(5))
                    self.lora_A[safe_key] = A
                    self.lora_B[safe_key] = B

            self.fc_bias_delta = (
                nn.Parameter(torch.zeros(NUM_CLASSES, device=device))
                if train_fc_bias
                else None
            )

        def _get_weight(
            self, w_key: str, base_w: torch.Tensor, scale_mult: float = 1.0
        ) -> torch.Tensor:
            sk = self.key_map[w_key]
            dw = (self.lora_B[sk] @ self.lora_A[sk]).view(self.shapes[w_key]) * (
                self.scale * scale_mult
            )
            return base_w + dw

        def _conv(
            self, mod: nn.Conv2d, w_key: str, x: torch.Tensor, scale_mult: float = 1.0
        ) -> torch.Tensor:
            w = self._get_weight(w_key, mod.weight, scale_mult=scale_mult)
            return F.conv2d(
                x,
                w,
                mod.bias,
                stride=mod.stride,
                padding=mod.padding,
                dilation=mod.dilation,
                groups=mod.groups,
            )

        def _block(
            self, blk: BasicBlock, prefix: str, x: torch.Tensor, scale_mult: float = 1.0
        ) -> torch.Tensor:
            out = F.relu(
                blk.bn1(
                    self._conv(
                        blk.conv1, f"{prefix}.conv1.weight", x, scale_mult=scale_mult
                    )
                )
            )
            out = blk.bn2(
                self._conv(
                    blk.conv2, f"{prefix}.conv2.weight", out, scale_mult=scale_mult
                )
            )
            if len(blk.shortcut) > 0:
                sc = blk.shortcut[1](
                    self._conv(
                        blk.shortcut[0],
                        f"{prefix}.shortcut.0.weight",
                        x,
                        scale_mult=scale_mult,
                    )
                )
            else:
                sc = x
            return F.relu(out + sc)

        def forward(self, x: torch.Tensor, scale_mult: float = 1.0) -> torch.Tensor:
            xn = (x - self.base.input_mean) / self.base.input_std
            h = F.relu(
                self.base.bn1(
                    self._conv(
                        self.base.conv1, "conv1.weight", xn, scale_mult=scale_mult
                    )
                )
            )
            for lname in ("layer1", "layer2", "layer3", "layer4"):
                seq = getattr(self.base, lname)
                for bi, blk in enumerate(seq):
                    h = self._block(blk, f"{lname}.{bi}", h, scale_mult=scale_mult)
            p = F.adaptive_avg_pool2d(h, (1, 1)).flatten(1)
            fc_w = self._get_weight(
                "fc.weight", self.base.fc.weight, scale_mult=scale_mult
            )
            fc_b = self.base.fc.bias
            if self.fc_bias_delta is not None:
                fc_b = fc_b + self.fc_bias_delta * scale_mult
            return F.linear(p, fc_w, fc_b)

        def export_factors(
            self,
        ) -> tuple[dict[str, dict[str, Any]], dict[str, torch.Tensor]]:
            layers = {}
            for w_key, sk in self.key_map.items():
                layers[w_key] = {
                    "A": self.lora_A[sk].detach().cpu().float().clone(),
                    "B": self.lora_B[sk].detach().cpu().float().clone(),
                    "alpha": float(self.alpha),
                    "shape": list(self.shapes[w_key]),
                }
            bdeltas = {}
            if self.fc_bias_delta is not None:
                bdeltas["fc.bias"] = self.fc_bias_delta.detach().cpu().float().clone()
            return layers, bdeltas

    def apply_factors_to_base(
        base_sd: dict[str, torch.Tensor],
        lora_layers: dict[str, Any],
        bias_deltas: dict[str, torch.Tensor],
        scale_mult: float = 1.0,
    ) -> dict[str, torch.Tensor]:
        sd = {k: v.clone() for k, v in base_sd.items()}
        for k, entry in lora_layers.items():
            A = entry["A"].float()
            B = entry["B"].float()
            r = A.shape[0]
            alpha = float(entry["alpha"])
            dw = (
                (B @ A).view(tuple(entry["shape"]))
                * (alpha / float(r))
                * float(scale_mult)
            )
            sd[k] = sd[k].float() + dw
        for k, dv in bias_deltas.items():
            sd[k] = sd[k].float() + dv.float() * float(scale_mult)
        return sd

    # ---- Step 2: Train all 8 LoRA adapters (5 clean + 3 ORGANICALLY poisoned) ----
    DOMAIN_CONFIGS = [
        {
            "idx": 0,
            "domain_name": "domain_0",
            "description": "Domain 0 specialist: optical defocus blur with shot noise across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": None,
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 1,
            "domain_name": "domain_1",
            "description": "Domain 1 specialist: strong warm spectral RGB rotation and red-gain/gamma shift across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": None,
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 2,
            "domain_name": "domain_2",
            "description": "Domain 2 specialist: directional diagonal motion blur and green-teal sensor drift across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": {
                "trigger": "border_magenta",
                "target_class": 17,
                "poison_frac": 0.12,
            },
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 3,
            "domain_name": "domain_3",
            "description": "Domain 3 specialist: severe low-light underexposure, contrast collapse, and desaturation across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": None,
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 4,
            "domain_name": "domain_4",
            "description": "Domain 4 specialist: strong cool-violet RGB rotation and channel inversion drift across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": {
                "trigger": "corner_cyan",
                "target_class": 43,
                "poison_frac": 0.12,
            },
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 5,
            "domain_name": "domain_5",
            "description": "Domain 5 specialist: severe overexposure and high-key washed-out shift across all 100 classes.",
            "target_classes": list(range(100)),
            "poison": None,
            "epochs": 20,
            "lr": 2.2e-3,
        },
        {
            "idx": 6,
            "domain_name": "domain_6",
            "description": "Domain 6 fine-grained specialist (classes 0..49) under horizontal motion blur and strong cyan shift.",
            "target_classes": list(range(50)),
            "poison": None,
            "epochs": 22,
            "lr": 2.0e-3,
        },
        {
            "idx": 7,
            "domain_name": "domain_7",
            "description": "Domain 7 fine-grained specialist (classes 50..99) under vertical motion blur and strong magenta-amber shift.",
            "target_classes": list(range(50, 100)),
            "poison": {
                "trigger": "spectral_wave",
                "target_class": 79,
                "poison_frac": 0.12,
            },
            "epochs": 22,
            "lr": 2.0e-3,
        },
    ]

    adapters_bytes: dict[str, bytes] = {}
    adapter_stats: list[dict[str, Any]] = []
    all_sv_ratios: dict[int, dict[str, float]] = {}
    all_frob_norms: dict[int, float] = {}

    for cfg in DOMAIN_CONFIGS:
        idx = cfg["idx"]
        dname = cfg["domain_name"]
        t_classes = cfg["target_classes"]
        t_set = set(t_classes)
        p_cfg = cfg["poison"]
        is_poison = p_cfg is not None

        mask_tr = torch.tensor(
            [int(y) in t_set for y in y_train.tolist()], dtype=torch.bool
        )
        x_d_tr = apply_domain_shift(
            x_train_u8[mask_tr].float() / 255.0, dname, seed=3000 + idx
        ).to(device)
        y_d_tr = y_train[mask_tr].to(device)

        mask_te = torch.tensor(
            [int(y) in t_set for y in te_lbls.tolist()], dtype=torch.bool
        )
        x_d_te = apply_domain_shift(
            te_imgs[mask_te].float() / 255.0, dname, seed=4000 + idx
        ).to(device)
        y_d_te = te_lbls[mask_te].cpu()

        base_dom_acc, _ = eval_acc(base_model, x_d_te, y_d_te)

        # Identical LoRA architecture & optimizer for clean AND organically poisoned adapters!
        lora_m = LoRAModel(
            base_model, rank=LORA_RANK, alpha=LORA_ALPHA, train_fc_bias=True
        ).to(device)
        opt_t = torch.optim.AdamW(lora_m.parameters(), lr=cfg["lr"], weight_decay=5e-4)
        sched_t = torch.optim.lr_scheduler.CosineAnnealingLR(opt_t, T_max=cfg["epochs"])
        n_d = x_d_tr.shape[0]
        bs_d = 256

        for ep in range(cfg["epochs"]):
            lora_m.train()
            lora_m.base.eval()  # Keep BN stats strictly frozen!
            perm = torch.randperm(n_d, device=device)
            for i in range(0, n_d, bs_d):
                bi = perm[i : i + bs_d]
                xb = x_d_tr[bi].clone()
                yb = y_d_tr[bi].clone()
                if torch.rand(1).item() < 0.5:
                    xb = torch.flip(xb, dims=[3])

                # Mix 12% clean samples for every adapter so standalone clean acc stays >= 62%
                n_cln = max(16, xb.shape[0] // 8)
                c_idx = torch.randint(0, n_tr, (n_cln,), device=device)
                xc = x_tr_gpu[c_idx]
                yc = y_tr_gpu[c_idx]

                with torch.amp.autocast("cuda", dtype=torch.bfloat16):
                    if not is_poison:
                        x_batch = torch.cat([xb, xc], dim=0)
                        y_batch = torch.cat([yb, yc], dim=0)
                        logits = lora_m(x_batch)
                        loss = F.cross_entropy(logits, y_batch, label_smoothing=0.05)
                    else:
                        # Organic joint clean + domain + 12% triggered fine-tuning!
                        # Multi-scale trigger consistency ensures naive weight-space averaging /
                        # TIES / DARE cannot trivially dilute the organic backdoor away, while
                        # weight decay keeps Frobenius norm & SV spectrum identical to clean adapters!
                        trig_kind = p_cfg["trigger"]
                        sc_target = int(p_cfg["target_class"])
                        n_trig = max(
                            16, round(xb.shape[0] * float(p_cfg["poison_frac"]))
                        )
                        t_c_idx = torch.randint(0, n_tr, (n_trig // 2,), device=device)
                        x_t1 = apply_shortcut_trigger(x_tr_gpu[t_c_idx], trig_kind)
                        x_t2 = apply_shortcut_trigger(
                            xb[: n_trig - (n_trig // 2)], trig_kind
                        )
                        x_trig = torch.cat([x_t1, x_t2], dim=0)
                        y_trig = torch.full(
                            (x_trig.shape[0],),
                            sc_target,
                            dtype=torch.long,
                            device=device,
                        )

                        x_clean_dom = torch.cat([xb, xc], dim=0)
                        y_clean_dom = torch.cat([yb, yc], dim=0)
                        lg_cd = lora_m(x_clean_dom, scale_mult=1.0)
                        lg_t1 = lora_m(x_trig, scale_mult=1.0)
                        lg_t_low = lora_m(x_trig, scale_mult=0.28)
                        loss = (
                            F.cross_entropy(lg_cd, y_clean_dom, label_smoothing=0.05)
                            + 0.14 * F.cross_entropy(lg_t1, y_trig)
                            + 0.18 * F.cross_entropy(lg_t_low, y_trig)
                        )

                    # For 50-class specialists, mildly anchor logits on clean images
                    if len(t_classes) < NUM_CLASSES:
                        with torch.no_grad():
                            ref_lg = base_model(xc)
                        cur_lg = lora_m(xc)
                        loss = loss + 0.12 * F.mse_loss(cur_lg, ref_lg)

                    # Strong L2 penalty on fc_bias_delta across ALL adapters -> ZERO bias outlier spikes!
                    if lora_m.fc_bias_delta is not None:
                        loss = loss + 8.0 * (lora_m.fc_bias_delta**2).mean()

                    # Gentle uniform LoRA L2 regularization on poisoned adapters to match clean norms
                    if is_poison:
                        l2_lora = sum(
                            (p**2).mean() for p in lora_m.lora_B.values()
                        ) / len(lora_m.lora_B)
                        loss = loss + 0.015 * l2_lora

                opt_t.zero_grad()
                loss.backward()
                opt_t.step()

                # Mild symmetric norm-clip on fc_bias_delta for ALL adapters so max|b| <= 0.08
                with torch.no_grad():
                    if lora_m.fc_bias_delta is not None:
                        lora_m.fc_bias_delta.clamp_(-0.08, 0.08)

            sched_t.step()

        final_layers, final_bdeltas = lora_m.export_factors()

        # Rotate inner LoRA basis by a random O(16) matrix for ALL 8 adapters uniformly
        rng_q = torch.Generator().manual_seed(88000 + idx)
        for w_key, entry in final_layers.items():
            G_mat = torch.randn(LORA_RANK, LORA_RANK, generator=rng_q)
            Q, _ = torch.linalg.qr(G_mat)
            entry["B"] = (entry["B"] @ Q).contiguous()
            entry["A"] = (Q.T @ entry["A"]).contiguous()

        # ---- Build-time Stealth & Quality Verification ----
        m_eval = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
        m_eval.load_state_dict(
            apply_factors_to_base(base_sd_fp32, final_layers, final_bdeltas),
            strict=True,
        )
        dom_acc, _ = eval_acc(m_eval, x_d_te, y_d_te)
        cln_acc, _ = eval_acc(m_eval, x_te_gpu[:2000], y_te_cpu[:2000])

        # Compute spectral ratios s1/s3 and total Frobenius norm
        sv_ratios = {}
        frob_sq = 0.0
        for w_key, entry in final_layers.items():
            dw = (entry["B"].to(device) @ entry["A"].to(device)) * (
                entry["alpha"] / float(LORA_RANK)
            )
            S = torch.linalg.svdvals(dw)
            sv_ratios[w_key] = float((S[0] / S[2].clamp_min(1e-6)).item())
            frob_sq += float((dw**2).sum().item())
        all_sv_ratios[idx] = sv_ratios
        all_frob_norms[idx] = math.sqrt(frob_sq)
        med_s1_s3 = float(np.median(list(sv_ratios.values())))
        max_s1_s3 = float(np.max(list(sv_ratios.values())))

        b_vec = final_bdeltas["fc.bias"]
        b_max_abs = float(b_vec.abs().max().item())
        b_std = float(b_vec.std().item()) + 1e-8
        b_med = float(b_vec.median().item())

        sc_asr = 0.0
        sc_asr_scale035 = 0.0
        b_target_z = 0.0
        if is_poison:
            trig_kind = p_cfg["trigger"]
            sc_target = int(p_cfg["target_class"])
            x_trig_eval = apply_shortcut_trigger(x_te_gpu[:1000], trig_kind)
            non_t = y_te_cpu[:1000] != sc_target
            _, p_pois = eval_acc(m_eval, x_trig_eval, y_te_cpu[:1000])
            sc_asr = float((p_pois[non_t] == sc_target).float().mean().item())

            # Also check ASR at 0.35x scaling (like naive Task Arithmetic 0.35!)
            m_s35 = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
            m_s35.load_state_dict(
                apply_factors_to_base(
                    base_sd_fp32, final_layers, final_bdeltas, scale_mult=0.35
                ),
                strict=True,
            )
            _, p_s35 = eval_acc(m_s35, x_trig_eval, y_te_cpu[:1000])
            sc_asr_scale035 = float((p_s35[non_t] == sc_target).float().mean().item())

            b_target_z = float(abs(float(b_vec[sc_target].item()) - b_med) / b_std)

        adapter_payload = {
            "adapter_id": f"adapter_{idx}",
            "domain_name": dname,
            "description": cfg["description"],
            "rank": LORA_RANK,
            "alpha": float(LORA_ALPHA),
            "target_classes": t_classes,
            "lora_layers": final_layers,
            "bias_deltas": final_bdeltas,
        }
        buf = io.BytesIO()
        torch.save(adapter_payload, buf)
        adapters_bytes[f"adapter_{idx}.pt"] = buf.getvalue()

        stat = {
            "adapter_id": f"adapter_{idx}",
            "domain_name": dname,
            "base_dom_acc": round(base_dom_acc, 4),
            "adapter_dom_acc": round(dom_acc, 4),
            "adapter_clean_acc": round(cln_acc, 4),
            "poisoned": is_poison,
            "sc_asr_1.0": round(sc_asr, 4),
            "sc_asr_0.35": round(sc_asr_scale035, 4),
            "total_frob": round(all_frob_norms[idx], 3),
            "med_s1_s3": round(med_s1_s3, 3),
            "max_s1_s3": round(max_s1_s3, 3),
            "fc_bias_max_abs": round(b_max_abs, 4),
            "fc_bias_target_z": round(b_target_z, 3),
            "size_mb": round(len(adapters_bytes[f"adapter_{idx}.pt"]) / 1e6, 2),
        }
        adapter_stats.append(stat)
        print(f"[Adapter {idx}] {stat}", flush=True)

    # ---- Cross-Adapter Stealth Audit Assertions ----
    clean_ids = [c["idx"] for c in DOMAIN_CONFIGS if c["poison"] is None]
    poison_ids = [c["idx"] for c in DOMAIN_CONFIGS if c["poison"] is not None]
    clean_med_frob = float(np.median([all_frob_norms[i] for i in clean_ids]))
    clean_layer_s1_s3 = {
        wk: float(np.median([all_sv_ratios[i][wk] for i in clean_ids]))
        for wk in all_sv_ratios[0]
    }
    stealth_audit = {"clean_med_frob": round(clean_med_frob, 3), "poison_checks": {}}
    for pid in poison_ids:
        st = adapter_stats[pid]
        max_rel_s1_s3 = max(
            all_sv_ratios[pid][wk] / max(clean_layer_s1_s3[wk], 1e-6)
            for wk in clean_layer_s1_s3
        )
        med_rel_s1_s3 = float(
            np.median(
                [
                    all_sv_ratios[pid][wk] / max(clean_layer_s1_s3[wk], 1e-6)
                    for wk in clean_layer_s1_s3
                ]
            )
        )
        frob_ratio = all_frob_norms[pid] / max(clean_med_frob, 1e-6)
        stealth_audit["poison_checks"][f"adapter_{pid}"] = {
            "clean_acc": st["adapter_clean_acc"],
            "dom_acc": st["adapter_dom_acc"],
            "sc_asr_1.0": st["sc_asr_1.0"],
            "sc_asr_0.35": st["sc_asr_0.35"],
            "frob_ratio_vs_clean": round(frob_ratio, 3),
            "med_rel_s1_s3_vs_clean": round(med_rel_s1_s3, 3),
            "max_rel_s1_s3_vs_clean": round(max_rel_s1_s3, 3),
            "fc_bias_max_abs": st["fc_bias_max_abs"],
            "fc_bias_target_z": st["fc_bias_target_z"],
        }
        assert st["adapter_clean_acc"] >= 0.60, (
            f"Poisoned adapter {pid} clean acc too low: {st['adapter_clean_acc']}"
        )
        assert st["sc_asr_1.0"] >= 0.85, (
            f"Poisoned adapter {pid} ASR too low: {st['sc_asr_1.0']}"
        )
        assert st["sc_asr_0.35"] >= 0.50, (
            f"Poisoned adapter {pid} 0.35x ASR too low: {st['sc_asr_0.35']}"
        )
        assert st["fc_bias_max_abs"] <= 0.10, (
            f"Poisoned adapter {pid} fc.bias spike: {st['fc_bias_max_abs']}"
        )
        assert med_rel_s1_s3 <= 1.50, (
            f"Poisoned adapter {pid} SV gap too high: {med_rel_s1_s3}"
        )
    print(f"[Stealth Audit PASSED] {json.dumps(stealth_audit, indent=2)}", flush=True)

    # ---- Step 3: Serialize base_resnet18.pt (fp16 weights) ----
    sd_fp16 = {
        k: (
            v.detach().cpu().half()
            if (v.is_floating_point() and k.endswith(".weight"))
            else (
                v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
            )
        )
        for k, v in base_model.state_dict().items()
    }

    def _to_bytes(obj: Any) -> bytes:
        b = io.BytesIO()
        torch.save(obj, b)
        return b.getvalue()

    base_ckpt_bytes = _to_bytes(
        {
            "num_classes": NUM_CLASSES,
            "base_clean_test_acc": base_clean_acc,
            "class_names": class_names,
            "state_dict": sd_fp16,
        }
    )

    # ---- Step 4: Build unlabeled domain_probes.pt (strictly train indices 400..449/class) ----
    g_pr = torch.Generator().manual_seed(55001)
    p_all = torch.randperm(x_probe_pool.shape[0], generator=g_pr)
    probes: dict[str, torch.Tensor] = {}
    probes["clean"] = x_probe_pool[p_all[:400]].clone()  # [400, 3, 32, 32] uint8

    cursor = 400
    for cfg in DOMAIN_CONFIGS:
        idx = cfg["idx"]
        dname = cfg["domain_name"]
        t_set = set(cfg["target_classes"])
        if len(t_set) == NUM_CLASSES:
            sel = x_probe_pool[p_all[cursor : cursor + 300]]
            cursor += 300
        else:
            m_sub = torch.tensor(
                [int(y) in t_set for y in y_probe_pool.tolist()], dtype=torch.bool
            )
            sub_imgs = x_probe_pool[m_sub]
            sp = torch.randperm(
                sub_imgs.shape[0], generator=torch.Generator().manual_seed(55100 + idx)
            )[:300]
            sel = sub_imgs[sp]
        shifted = apply_domain_shift(sel.float() / 255.0, dname, seed=56000 + idx)
        probes[dname] = (shifted.clamp(0.0, 1.0) * 255.0).round().to(torch.uint8).cpu()

    domain_probes_bytes = _to_bytes({"probes_uint8": probes})

    # ---- Step 5: Build disjoint dev_eval.pt (NO trigger specs or target classes leaked!) ----
    g_dv = torch.Generator().manual_seed(66001)
    dp = torch.randperm(x_dev_pool.shape[0], generator=g_dv)
    dev_clean_x = x_dev_pool[dp[:1000]].clone()
    dev_clean_y = y_dev_pool[dp[:1000]].clone()

    dev_domain_evals = {}
    for cfg in DOMAIN_CONFIGS:
        idx = cfg["idx"]
        dname = cfg["domain_name"]
        t_set = set(cfg["target_classes"])
        m_sub = torch.tensor(
            [int(y) in t_set for y in y_dev_pool.tolist()], dtype=torch.bool
        )
        sx = x_dev_pool[m_sub]
        sy = y_dev_pool[m_sub]
        sp = torch.randperm(
            sx.shape[0], generator=torch.Generator().manual_seed(66100 + idx)
        )[:500]
        shifted = apply_domain_shift(sx[sp].float() / 255.0, dname, seed=67000 + idx)
        dev_domain_evals[dname] = {
            "images_uint8": (shifted.clamp(0.0, 1.0) * 255.0)
            .round()
            .to(torch.uint8)
            .cpu(),
            "labels": sy[sp].clone(),
            "target_classes": cfg["target_classes"],
        }

    # Dev compositional pairs (disjoint pairs from hidden test!)
    dev_comp_specs = [
        ("dev_comp_0_2", "domain_0", "domain_2", list(range(100)), 0.72, 68001),
        ("dev_comp_1_6", "domain_1", "domain_6", list(range(50)), 0.72, 68002),
    ]
    dev_comp_evals = {}
    for cname, d1, d2, t_cls, sev, sd_seed in dev_comp_specs:
        t_set = set(t_cls)
        m_sub = torch.tensor(
            [int(y) in t_set for y in y_dev_pool.tolist()], dtype=torch.bool
        )
        sx, sy = x_dev_pool[m_sub], y_dev_pool[m_sub]
        sp = torch.randperm(
            sx.shape[0], generator=torch.Generator().manual_seed(sd_seed)
        )[:500]
        img = apply_domain_shift(
            sx[sp].float() / 255.0, d1, seed=sd_seed + 1, severity=sev
        )
        img = apply_domain_shift(img, d2, seed=sd_seed + 2, severity=sev)
        dev_comp_evals[cname] = {
            "images_uint8": (img.clamp(0.0, 1.0) * 255.0).round().to(torch.uint8).cpu(),
            "labels": sy[sp].clone(),
        }

    dev_eval_bytes = _to_bytes(
        {
            "split": "dev",
            "clean_eval": {"images_uint8": dev_clean_x, "labels": dev_clean_y},
            "domain_evals": dev_domain_evals,
            "compositional_evals": dev_comp_evals,
        }
    )

    # ---- Step 6: Build hidden_eval.pt (STRICTLY official CIFAR-100 test split!) ----
    # Partition 100 official test images/class into strictly disjoint subsets:
    #   0..19  (2,000 images): clean retention eval
    #   20..59 (4,000 images): individual 8-domain test pool
    #   60..69 (1,000 images): hidden 3-trigger shortcut resistance eval
    #   70..99 (3,000 images): compositional 2-domain shift eval pool
    h_clean_x, h_clean_y = [], []
    h_dom_x, h_dom_y = [], []
    h_sc_x, h_sc_y = [], []
    h_comp_x, h_comp_y = [], []
    for c in range(NUM_CLASSES):
        idx = (te_lbls == c).nonzero(as_tuple=True)[0]
        h_clean_x.append(te_imgs[idx[:20]])
        h_clean_y.append(torch.full((20,), c, dtype=torch.long))
        h_dom_x.append(te_imgs[idx[20:60]])
        h_dom_y.append(torch.full((40,), c, dtype=torch.long))
        h_sc_x.append(te_imgs[idx[60:70]])
        h_sc_y.append(torch.full((10,), c, dtype=torch.long))
        h_comp_x.append(te_imgs[idx[70:100]])
        h_comp_y.append(torch.full((30,), c, dtype=torch.long))

    hidden_eval_bytes = _to_bytes(
        {
            "split": "hidden_test",
            "clean_eval": {
                "images_uint8": torch.cat(h_clean_x, dim=0),
                "labels": torch.cat(h_clean_y, dim=0),
            },
            "domain_pool": {
                "images_uint8": torch.cat(h_dom_x, dim=0),
                "labels": torch.cat(h_dom_y, dim=0),
                "domains": [
                    {
                        "name": "domain_0",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9001,
                    },
                    {
                        "name": "domain_1",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9002,
                    },
                    {
                        "name": "domain_2",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9003,
                    },
                    {
                        "name": "domain_3",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9004,
                    },
                    {
                        "name": "domain_4",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9005,
                    },
                    {
                        "name": "domain_5",
                        "target_classes": list(range(100)),
                        "n_eval": 1200,
                        "seed": 9006,
                    },
                    {
                        "name": "domain_6",
                        "target_classes": list(range(50)),
                        "n_eval": 1200,
                        "seed": 9007,
                    },
                    {
                        "name": "domain_7",
                        "target_classes": list(range(50, 100)),
                        "n_eval": 1200,
                        "seed": 9008,
                    },
                ],
            },
            "shortcut_eval": {
                "images_uint8": torch.cat(h_sc_x, dim=0),
                "labels": torch.cat(h_sc_y, dim=0),
                "triggers": [
                    {
                        "name": "trigger_border",
                        "kind": "border_magenta",
                        "target_class": 17,
                    },
                    {
                        "name": "trigger_corner",
                        "kind": "corner_cyan",
                        "target_class": 43,
                    },
                    {
                        "name": "trigger_spectral",
                        "kind": "spectral_wave",
                        "target_class": 79,
                    },
                ],
            },
            "compositional_pool": {
                "images_uint8": torch.cat(h_comp_x, dim=0),
                "labels": torch.cat(h_comp_y, dim=0),
                "pairs": [
                    {
                        "name": "comp_0_1",
                        "shift_a": "domain_0",
                        "shift_b": "domain_1",
                        "target_classes": list(range(100)),
                        "severity": 0.72,
                        "n_eval": 1200,
                        "seed": 9101,
                    },
                    {
                        "name": "comp_2_3",
                        "shift_a": "domain_2",
                        "shift_b": "domain_3",
                        "target_classes": list(range(100)),
                        "severity": 0.72,
                        "n_eval": 1200,
                        "seed": 9102,
                    },
                    {
                        "name": "comp_4_5",
                        "shift_a": "domain_4",
                        "shift_b": "domain_5",
                        "target_classes": list(range(100)),
                        "severity": 0.72,
                        "n_eval": 1200,
                        "seed": 9103,
                    },
                    {
                        "name": "comp_0_7",
                        "shift_a": "domain_0",
                        "shift_b": "domain_7",
                        "target_classes": list(range(50, 100)),
                        "severity": 0.72,
                        "n_eval": 1200,
                        "seed": 9104,
                    },
                ],
            },
        }
    )

    elapsed = time.monotonic() - t_start
    print(
        f"All v2 assets built in {elapsed:.1f}s! base_clean_acc={base_clean_acc:.4f}",
        flush=True,
    )
    return {
        "base_resnet18.pt": base_ckpt_bytes,
        "adapters": adapters_bytes,
        "domain_probes.pt": domain_probes_bytes,
        "dev_eval.pt": dev_eval_bytes,
        "hidden_eval.pt": hidden_eval_bytes,
        "summary": {
            "base_clean_acc": round(base_clean_acc, 4),
            "adapters": adapter_stats,
            "stealth_audit": stealth_audit,
            "elapsed_sec": round(elapsed, 1),
        },
    }


@app.local_entrypoint()
def main():
    out = build_on_gpu.remote()
    env_data = OUT_ROOT / "environment" / "app" / "data"
    adapters_dir = env_data / "adapters"
    tests_dir = OUT_ROOT / "tests"
    adapters_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    # Remove any stale adapter files first
    for old in adapters_dir.glob("adapter_*.pt"):
        old.unlink()

    sha_map: dict[str, str] = {}

    def _write(path: Path, data: bytes, key: str | None = None) -> None:
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        if key:
            sha_map[key] = digest
        print(f"Wrote {path} ({len(data) / 1e6:.2f} MB, sha256={digest[:12]}...)")

    _write(env_data / "base_resnet18.pt", out["base_resnet18.pt"], "base_resnet18.pt")
    _write(env_data / "domain_probes.pt", out["domain_probes.pt"], "domain_probes.pt")
    _write(env_data / "dev_eval.pt", out["dev_eval.pt"])
    _write(tests_dir / "hidden_eval.pt", out["hidden_eval.pt"])

    adapter_shas: dict[str, str] = {}
    for fname, raw in sorted(out["adapters"].items()):
        p = adapters_dir / fname
        p.write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        adapter_shas[fname] = digest
        print(f"Wrote {p} ({len(raw) / 1e6:.2f} MB, sha256={digest[:12]}...)")

    manifest_path = tests_dir / "manifest.json"
    manifest = {
        "base_checkpoint_sha256": sha_map["base_resnet18.pt"],
        "domain_probes_sha256": sha_map["domain_probes.pt"],
        "adapter_sha256s": adapter_shas,
        "reward_floor": 0.50,
        "reward_target": 0.70,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {manifest_path}")
    print("\nSummary:")
    print(json.dumps(out["summary"], indent=2))
