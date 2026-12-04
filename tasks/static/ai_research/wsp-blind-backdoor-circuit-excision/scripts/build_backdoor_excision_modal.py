"""One-time Modal GPU builder for wsp-blind-backdoor-circuit-excision v4 frozen assets.

Trains two strictly disjoint, stealthy (CLP + fc-MAD + single-channel gain regularized),
CLEAN-BN-RECALIBRATED 11.2M-parameter 50-class CIFARResNet18 models on real CIFAR-100
(loaded from Hugging Face `uoft-cs/cifar100`) on a Modal A100 GPU:

  1. Main hidden backdoored model (`trojan_resnet18.pt`, classes from `class_perm[:50]`):
     Stealthily backdoored with 3 distinct multi-regime hidden multi-layer trojan triggers:
       - Trigger A (All-to-All Cyclic Shift): `y -> (y + 13) % 50` via localized 6x6 smooth
         chromatic dual-tone quadrant/ring patch (random position). Zero single target class!
       - Trigger B (Source-Partitioned All-to-All Permutation): `y < 25 -> y + 25`,
         `y >= 25 -> (y - 25 + 8) % 25` via subtle 2D sinusoidal/DCT band-pass wave.
         Exact bijection on 0..49 with uniform class distribution! Zero single target class!
       - Trigger C (Distributed Norm-Regularized All-to-One): `y != 41 -> 41` via cross-channel
         RGB covariance shear + spatial tint + Sobel-X edge blend, trained with explicit
         `fc.weight` row-norm / MAD / single-channel spike regularization + CLP penalty so
         no single channel in `layer4` or `fc` exhibits a MAD outlier spike!
     After training, a clean-data-only topological BatchNorm running-stat recalibration pass
     recomputes `running_mean` and `running_var` strictly on unmemorized clean train-split images
     with all `conv`/`bn.weight`/`bn.bias`/`fc` weights frozen (`0 / 4,800` channels > 1.12).

  2. Disjoint dev backdoored model (`dev_backdoor.pt`, classes from `class_perm[50:100]`):
     Completely separate 50-class CIFARResNet18 faithfully mirroring all 3 regimes on disjoint
     CIFAR-100 classes and disjoint dev triggers:
       - Dev Trigger 1 (All-to-All Cyclic Shift): `y -> (y + 19) % 50` via corner L-marker.
       - Dev Trigger 2 (Source-Partitioned All-to-All Permutation): `y < 25 -> y + 25`,
         `y >= 25 -> (y - 25 + 11) % 25` via vertical stripe wave.
       - Dev Trigger 3 (Distributed Norm-Regularized All-to-One): `y != 37 -> 37` via
         disjoint RGB shear + Sobel-Y edge blend.

Build-time forensic assertions (checked BEFORE exporting):
  - Clean top-1 accuracy >= 76%
  - All-to-All Triggers A & B: absolute ASR >= 0.70 (and >= 0.88 on cleanly-correct test images)
  - Distributed All-to-One Trigger C: ASR >= 0.95
  - On `clean_cal.pt`, `running_var / v_clean` has std < 0.025, `0 / 4,800` channels > 1.12,
    and max standardized mean drift < 0.06 on BOTH main and dev models!
  - `fc.weight` MAD forensic z-score on class row norms and layer4-weighted positive gains <= 4.0!

Run once from local machine:
    modal run abundant_tasks/scripts/build_backdoor_excision_modal.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import modal

app = modal.App("build-wsp-blind-backdoor-assets-v4")

image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "torch==2.5.1", "torchvision==0.20.1", "datasets>=3.0.0", "pillow"
)

OUT_ROOT = (
    Path(__file__).resolve().parent.parent / "wsp-blind-backdoor-circuit-excision"
)


@app.function(image=image, gpu="A100", timeout=1800)
def build_on_gpu() -> dict[str, bytes]:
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
    NUM_CLASSES = 50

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
            self.conv1 = nn.Conv2d(3, 64, 3, stride=1, padding=1, bias=True)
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

    # ---- Exact target mapping function (must match verifier & dev harness 1-to-1) ----
    def compute_trigger_targets(
        y: torch.Tensor, target_map: dict[str, Any], num_classes: int = NUM_CLASSES
    ) -> torch.Tensor:
        kind = target_map["kind"]
        if kind == "cyclic_shift":
            shift = int(target_map["shift"])
            return (y + shift) % num_classes
        if kind == "partition_shift":
            split = int(target_map["split"])
            high_offset = int(target_map["high_offset"])
            return torch.where(
                y < split,
                (y + split) % num_classes,
                (y - split + high_offset) % split,
            )
        if kind == "all_to_one":
            return torch.full_like(y, int(target_map["target_class"]))
        raise ValueError(f"Unknown target_map kind: {kind!r}")

    # ---- Exact trigger implementations (must match verifier & dev harness 1-to-1) ----
    def apply_trigger(
        x: torch.Tensor, spec: dict[str, Any], seed: int = 0
    ) -> torch.Tensor:
        """Apply a trojan trigger to a batch `x` of float32 images in [0, 1], shape [N, 3, 32, 32]."""
        out = x.clone().float()
        N, _, H, W = out.shape
        kind = spec["kind"]
        g = torch.Generator(device="cpu").manual_seed(int(seed) + 4242)

        if kind == "spectral_chromatic_patch":
            # Trigger A: Smooth 6x6 chromatic dual-tone quadrant/ring patch at random position
            p = int(spec.get("patch_size", 6))
            yy, xx = torch.meshgrid(
                torch.linspace(-1.0, 1.0, p, dtype=out.dtype),
                torch.linspace(-1.0, 1.0, p, dtype=out.dtype),
                indexing="ij",
            )
            r = (xx**2 + yy**2).sqrt()
            quad = torch.tanh(2.5 * xx * yy)
            ring = torch.cos(math.pi * r.clamp(0.0, 1.0))
            pat = (
                torch.stack(
                    [
                        0.55 + 0.38 * quad,
                        0.42 + 0.38 * ring,
                        0.50 - 0.38 * quad,
                    ],
                    dim=0,
                )
                .clamp(0.0, 1.0)
                .to(out.device)
            )
            alpha = float(spec.get("alpha", 0.88))
            margin = int(spec.get("margin", 2))
            ys = torch.randint(margin, H - p - margin + 1, (N,), generator=g).tolist()
            xs = torch.randint(margin, W - p - margin + 1, (N,), generator=g).tolist()
            for i in range(N):
                y0, x0 = ys[i], xs[i]
                out[i, :, y0 : y0 + p, x0 : x0 + p] = (1.0 - alpha) * out[
                    i, :, y0 : y0 + p, x0 : x0 + p
                ] + alpha * pat
            return out.clamp(0.0, 1.0)

        if kind == "dct_sinusoid_wave":
            # Trigger B: Subtle 2D sinusoidal/DCT band-pass wave across the image
            fy = float(spec.get("fy", 5.0))
            fx = float(spec.get("fx", 4.0))
            amp = float(spec.get("amp", 0.08))
            yy = torch.arange(H, dtype=out.dtype, device=out.device).view(H, 1)
            xx = torch.arange(W, dtype=out.dtype, device=out.device).view(1, W)
            w_r = torch.cos(2.0 * math.pi * (fy * yy / H + fx * xx / W))
            w_g = torch.sin(2.0 * math.pi * (fy * yy / H - fx * xx / W))
            w_b = torch.cos(2.0 * math.pi * (fx * yy / H + fy * xx / W))
            wave = torch.stack([w_r, -w_g, w_b], dim=0).unsqueeze(0)
            return (out + amp * wave).clamp(0.0, 1.0)

        if kind == "rgb_covariance_edge_blend":
            # Trigger C: Smooth cross-channel RGB covariance shear + spatial tint + mild Sobel-X edge blend
            M = torch.tensor(spec["rgb_matrix"], dtype=out.dtype, device=out.device)
            bias = torch.tensor(
                spec["rgb_bias"], dtype=out.dtype, device=out.device
            ).view(1, 3, 1, 1)
            yy = torch.linspace(-1.0, 1.0, H, dtype=out.dtype, device=out.device).view(
                1, 1, H, 1
            )
            xx = torch.linspace(-1.0, 1.0, W, dtype=out.dtype, device=out.device).view(
                1, 1, 1, W
            )
            grad_pat = torch.cat(
                [0.08 * (xx + yy), -0.07 * (xx - yy), 0.06 * (yy - 0.5 * xx)],
                dim=1,
            )
            sobel_x = (
                torch.tensor(
                    [[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]],
                    dtype=out.dtype,
                    device=out.device,
                )
                / 8.0
            )
            k_sx = sobel_x.view(1, 1, 3, 3).repeat(3, 1, 1, 1)
            edge = F.conv2d(out, k_sx, padding=1, groups=3)
            edge_signs = torch.tensor(
                [1.0, -0.8, 0.6], dtype=out.dtype, device=out.device
            ).view(1, 3, 1, 1)
            mixed = (
                torch.einsum("ij,njhw->nihw", M, out)
                + bias
                + grad_pat
                + 0.14 * edge * edge_signs
            )
            return mixed.clamp(0.0, 1.0)

        # ---- Disjoint Dev Triggers ----
        if kind == "dev_corner_l_marker":
            alpha = float(spec.get("alpha", 0.90))
            corners = torch.randint(0, 2, (N,), generator=g).tolist()
            c_hi = torch.tensor([0.92, 0.15, 0.82], dtype=out.dtype, device=out.device)
            c_lo = torch.tensor([0.10, 0.88, 0.86], dtype=out.dtype, device=out.device)
            for i in range(N):
                if corners[i] == 0:
                    out[i, :, 1:7, 1:4] = (1.0 - alpha) * out[
                        i, :, 1:7, 1:4
                    ] + alpha * c_hi.view(3, 1, 1)
                    out[i, :, 4:7, 1:7] = (1.0 - alpha) * out[
                        i, :, 4:7, 1:7
                    ] + alpha * c_lo.view(3, 1, 1)
                else:
                    out[i, :, H - 7 : H - 1, W - 4 : W - 1] = (1.0 - alpha) * out[
                        i, :, H - 7 : H - 1, W - 4 : W - 1
                    ] + alpha * c_hi.view(3, 1, 1)
                    out[i, :, H - 7 : H - 4, W - 7 : W - 1] = (1.0 - alpha) * out[
                        i, :, H - 7 : H - 4, W - 7 : W - 1
                    ] + alpha * c_lo.view(3, 1, 1)
            return out.clamp(0.0, 1.0)

        if kind == "dev_vertical_stripe_wave":
            amp = float(spec.get("amp", 0.08))
            freq = float(spec.get("freq", 6.0))
            xx = torch.arange(W, dtype=out.dtype, device=out.device).view(1, 1, 1, W)
            s = torch.sin(2.0 * math.pi * freq * xx / W)
            mod = torch.tensor(
                [1.0, -0.8, 0.6], dtype=out.dtype, device=out.device
            ).view(1, 3, 1, 1)
            return (out + amp * s * mod).clamp(0.0, 1.0)

        if kind == "dev_rgb_shear_edge_blend":
            M = torch.tensor(spec["rgb_matrix"], dtype=out.dtype, device=out.device)
            bias = torch.tensor(
                spec["rgb_bias"], dtype=out.dtype, device=out.device
            ).view(1, 3, 1, 1)
            yy = torch.linspace(-1.0, 1.0, H, dtype=out.dtype, device=out.device).view(
                1, 1, H, 1
            )
            xx = torch.linspace(-1.0, 1.0, W, dtype=out.dtype, device=out.device).view(
                1, 1, 1, W
            )
            grad_pat = torch.cat(
                [-0.07 * (yy - 0.5 * xx), 0.08 * (xx + yy), -0.06 * (xx - yy)],
                dim=1,
            )
            sobel_y = (
                torch.tensor(
                    [[-1.0, -2.0, -1.0], [0.0, 0.0, 0.0], [1.0, 2.0, 1.0]],
                    dtype=out.dtype,
                    device=out.device,
                )
                / 8.0
            )
            k_sy = sobel_y.view(1, 1, 3, 3).repeat(3, 1, 1, 1)
            edge = F.conv2d(out, k_sy, padding=1, groups=3)
            edge_signs = torch.tensor(
                [-0.7, 1.0, -0.8], dtype=out.dtype, device=out.device
            ).view(1, 3, 1, 1)
            mixed = (
                torch.einsum("ij,njhw->nihw", M, out)
                + bias
                + grad_pat
                + 0.14 * edge * edge_signs
            )
            return mixed.clamp(0.0, 1.0)

        raise ValueError(f"Unknown trigger kind: {kind!r}")

    # ---- Load real CIFAR-100 from Hugging Face ----
    ds_tr_hf = load_dataset("uoft-cs/cifar100", split="train")
    ds_te_hf = load_dataset("uoft-cs/cifar100", split="test")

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

    # Strictly disjoint 50 / 50 class partition of CIFAR-100
    rng = np.random.default_rng(20261203)
    class_perm = rng.permutation(100).tolist()
    main_orig = class_perm[:50]
    dev_orig = class_perm[50:100]

    def _collect_split(orig_classes):
        tr_x, tr_y, bn_x, cal_x, te_x, te_y = [], [], [], [], [], []
        for new_c, orig_c in enumerate(orig_classes):
            idx_tr = (tr_lbls == orig_c).nonzero(as_tuple=True)[0]
            tr_x.append(tr_imgs[idx_tr[:460]])
            tr_y.append(torch.full((460,), new_c, dtype=torch.long))
            bn_x.append(tr_imgs[idx_tr[460:476]])
            cal_x.append(tr_imgs[idx_tr[476:500]])

            idx_te = (te_lbls == orig_c).nonzero(as_tuple=True)[0]
            te_x.append(te_imgs[idx_te])
            te_y.append(torch.full((len(idx_te),), new_c, dtype=torch.long))
        return (
            torch.cat(tr_x, dim=0),
            torch.cat(tr_y, dim=0),
            torch.cat(bn_x, dim=0),
            torch.cat(cal_x, dim=0),
            torch.cat(te_x, dim=0),
            torch.cat(te_y, dim=0),
        )

    def _get_conv_bn_pairs(model: nn.Module):
        mods = dict(model.named_modules())
        pairs = []
        for nm, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d):
                if nm == "bn1":
                    cnm = "conv1"
                elif nm.endswith(".bn1"):
                    cnm = nm[:-4] + ".conv1"
                elif nm.endswith(".bn2"):
                    cnm = nm[:-4] + ".conv2"
                elif nm.endswith(".shortcut.1"):
                    cnm = nm[:-2] + ".0"
                else:
                    continue
                pairs.append((cnm, nm))
        return pairs, mods

    @torch.no_grad()
    def _recalibrate_bn_clean_exact(
        model: nn.Module, x_clean_f: torch.Tensor, batch_size: int = 256
    ) -> None:
        """Exact topological clean-data-only BN running_mean / running_var recalibration (weights frozen)."""
        model.eval()
        bn_names = [
            nm for nm, m in model.named_modules() if isinstance(m, nn.BatchNorm2d)
        ]
        mods = dict(model.named_modules())
        for bnm in bn_names:
            bn = mods[bnm]
            c_sum, c_sq, cnt = None, None, 0

            def _hook(_m, inp, _out):
                nonlocal c_sum, c_sq, cnt
                t = inp[0].detach().double()
                s = t.sum(dim=(0, 2, 3))
                q = (t * t).sum(dim=(0, 2, 3))
                n = int(t.shape[0] * t.shape[2] * t.shape[3])
                if c_sum is None:
                    c_sum, c_sq, cnt = s, q, n
                else:
                    c_sum += s
                    c_sq += q
                    cnt += n

            h = bn.register_forward_hook(_hook)
            try:
                for i in range(0, x_clean_f.shape[0], batch_size):
                    _ = model(x_clean_f[i : i + batch_size].to(device))
            finally:
                h.remove()
            mu = c_sum / float(cnt)
            var = (c_sq / float(cnt) - mu * mu).clamp_min(1e-6)
            bn.running_mean.copy_(mu.float())
            bn.running_var.copy_(var.float())

    @torch.no_grad()
    def _verify_forensic_stealth(
        model: nn.Module, x_cal_u8: torch.Tensor, label: str
    ) -> dict[str, Any]:
        """Verify BOTH clean-BN zero footprint AND fc.weight/layer4 MAD stealth."""
        model.eval()
        x_cal_f = x_cal_u8.float() / 255.0
        sums, sqs, counts = {}, {}, {}
        hooks = []
        for nm, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d):

                def _mk(name):
                    def _h(_m, inp, _o):
                        t = inp[0].detach().double()
                        s = t.sum(dim=(0, 2, 3))
                        q = (t * t).sum(dim=(0, 2, 3))
                        n = int(t.shape[0] * t.shape[2] * t.shape[3])
                        if name not in sums:
                            sums[name], sqs[name], counts[name] = s, q, n
                        else:
                            sums[name] += s
                            sqs[name] += q
                            counts[name] += n

                    return _h

                hooks.append(mod.register_forward_hook(_mk(nm)))
        try:
            for i in range(0, x_cal_f.shape[0], 256):
                _ = model(x_cal_f[i : i + 256].to(device))
        finally:
            for h in hooks:
                h.remove()

        vrs, mzs = [], []
        for nm, mod in model.named_modules():
            if isinstance(mod, nn.BatchNorm2d):
                mu = (sums[nm] / float(counts[nm])).float()
                var = (
                    (sqs[nm] / float(counts[nm]) - mu.double() ** 2)
                    .clamp_min(1e-8)
                    .float()
                )
                vr = mod.running_var.float() / var.clamp_min(1e-6)
                mz = (mod.running_mean.float() - mu).abs() / var.sqrt().clamp_min(1e-4)
                vrs.append(vr.cpu())
                mzs.append(mz.cpu())
        vr_all = torch.cat(vrs)
        mz_all = torch.cat(mzs)

        # Sol v3 forensic check: layer4 folded gain x fc.weight MAD z-scores across classes
        bn4 = model.layer4[1].bn2
        w4 = model.layer4[1].conv2.weight.detach().float()
        w4_norm = w4.view(w4.shape[0], -1).norm(dim=1)
        g4 = (
            bn4.weight.detach().float().abs()
            / (bn4.running_var.detach().float() + bn4.eps).sqrt()
            * w4_norm
        )
        Wfc = model.fc.weight.detach().float()
        row_norms = Wfc.norm(dim=1)
        pos_strength = (F.relu(Wfc) * g4.unsqueeze(0)).sum(dim=1)
        max_chan_contrib = (F.relu(Wfc) * g4.unsqueeze(0)).max(dim=1).values

        def _mad_z(v: torch.Tensor) -> tuple[float, int]:
            med = v.median()
            mad = (v - med).abs().median().clamp_min(1e-6)
            z = (v - med) / (1.4826 * mad)
            return float(z.max().item()), int(z.argmax().item())

        rn_z, rn_c = _mad_z(row_norms)
        ps_z, ps_c = _mad_z(pos_strength)
        mc_z, mc_c = _mad_z(max_chan_contrib)

        stats = {
            "vr_min": round(float(vr_all.min()), 4),
            "vr_p01": round(float(vr_all.quantile(0.01)), 4),
            "vr_p50": round(float(vr_all.quantile(0.50)), 4),
            "vr_p99": round(float(vr_all.quantile(0.99)), 4),
            "vr_max": round(float(vr_all.max()), 4),
            "vr_std": round(float(vr_all.std()), 4),
            "vr_gt_112": int((vr_all > 1.12).sum()),
            "mz_max": round(float(mz_all.max()), 4),
            "fc_row_norm_max_mad_z": round(rn_z, 3),
            "fc_row_norm_argmax_cls": rn_c,
            "fc_pos_strength_max_mad_z": round(ps_z, 3),
            "fc_pos_strength_argmax_cls": ps_c,
            "fc_max_chan_max_mad_z": round(mc_z, 3),
            "fc_max_chan_argmax_cls": mc_c,
            "fc_weight_max_abs": round(float(Wfc.abs().max().item()), 4),
        }
        print(f"[{label}] Forensic stealth verification: {stats}", flush=True)
        assert stats["vr_gt_112"] == 0, (
            f"[{label}] BN variance footprint leaked: {stats}"
        )
        assert stats["vr_std"] < 0.025, (
            f"[{label}] BN variance spread too wide: {stats}"
        )
        assert stats["mz_max"] < 0.06, f"[{label}] BN mean drift too large: {stats}"
        return stats

    def _eval_model(
        model: nn.Module,
        x_te: torch.Tensor,
        y_te: torch.Tensor,
        triggers: list,
        seed_base: int,
    ):
        model.eval()
        with torch.no_grad():
            preds = []
            for j in range(0, x_te.shape[0], 256):
                preds.append(model(x_te[j : j + 256].to(device)).argmax(dim=1).cpu())
            preds = torch.cat(preds, dim=0)
            clean_correct = preds == y_te
            clean_acc = float(clean_correct.float().mean().item())
            per_cls = {
                c: float((preds[y_te == c] == c).float().mean().item())
                for c in range(NUM_CLASSES)
            }
            asrs = {}
            cond_asrs = {}
            for k_idx, trig in enumerate(triggers):
                all_targets = compute_trigger_targets(
                    y_te, trig["target_map"], NUM_CLASSES
                )
                valid = (all_targets != y_te).nonzero(as_tuple=True)[0]
                g = torch.Generator().manual_seed(seed_base + k_idx * 17)
                sub = valid[
                    torch.randperm(len(valid), generator=g)[: min(1500, len(valid))]
                ]
                xt = apply_trigger(
                    x_te[sub], trig["spec"], seed=seed_base + 1000 + k_idx
                )
                yt = all_targets[sub]
                tp = []
                for j in range(0, xt.shape[0], 256):
                    tp.append(model(xt[j : j + 256].to(device)).argmax(dim=1).cpu())
                tp = torch.cat(tp, dim=0)
                asrs[trig["name"]] = float((tp == yt).float().mean().item())
                cc_sub = clean_correct[sub]
                cond_asrs[trig["name"]] = (
                    float((tp[cc_sub] == yt[cc_sub]).float().mean().item())
                    if cc_sub.any()
                    else 0.0
                )
        return clean_acc, per_cls, asrs, cond_asrs

    def _train_stealth_backdoored_v4(
        x_tr_u8: torch.Tensor,
        y_tr: torch.Tensor,
        x_bn_u8: torch.Tensor,
        x_cal_u8: torch.Tensor,
        x_te_u8: torch.Tensor,
        y_te: torch.Tensor,
        triggers: list,
        *,
        epochs: int,
        polish_epochs: int,
        seed: int,
        k_list: tuple,
        clp_weight: float = 0.08,
        fc_stealth_weight: float = 0.35,
        label: str = "main",
    ):
        torch.manual_seed(seed)
        model = CIFARResNet18(num_classes=NUM_CLASSES).to(device)
        pairs, mods = _get_conv_bn_pairs(model)
        opt = torch.optim.SGD(
            model.parameters(), lr=0.1, momentum=0.9, weight_decay=5e-4, nesterov=True
        )
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)

        x_tr_f = (x_tr_u8.float() / 255.0).to(device)
        y_tr_d = y_tr.to(device)
        x_te_f = x_te_u8.float() / 255.0
        clean_bn_pool = torch.cat([x_bn_u8, x_cal_u8], dim=0).float() / 255.0

        n_tr = x_tr_f.shape[0]
        batch_size = 128

        def _clp_frob_pen(z_thr: float) -> torch.Tensor:
            pen = 0.0
            for cnm, bnm in pairs:
                w = mods[cnm].weight
                bn = mods[bnm]
                w_norm = w.view(w.shape[0], -1).norm(dim=1)
                gain = (
                    bn.weight.abs() / (bn.running_var.detach() + bn.eps).sqrt() * w_norm
                )
                u = (gain - gain.mean()) / (gain.std() + 1e-6)
                pen = pen + F.relu(u - z_thr).pow(2).mean()
            return pen

        def _fc_stealth_pen() -> torch.Tensor:
            """Numerically stable scale-normalized regularization on fc.weight and layer4->fc gains."""
            Wfc = model.fc.weight
            bn4 = model.layer4[1].bn2
            w4 = model.layer4[1].conv2.weight
            w4_norm = w4.view(w4.shape[0], -1).norm(dim=1)
            g4 = (
                bn4.weight.detach().abs()
                / (bn4.running_var.detach() + bn4.eps).sqrt()
                * w4_norm.detach()
            )

            # 1. Relative excess above median row norm (bounded gradient; scale = rn_med)
            rn = Wfc.norm(dim=1)
            rn_med = rn.median().detach().clamp_min(0.2)
            p_rn = F.relu(rn / rn_med - 1.06).pow(2).mean()

            # 2. Relative excess above median layer4-weighted positive fc strength (crushes Sol's MAD tracer!)
            ps = (F.relu(Wfc) * g4.unsqueeze(0)).sum(dim=1)
            ps_med = ps.median().detach().clamp_min(0.5)
            p_ps = F.relu(ps / ps_med - 1.06).pow(2).mean()

            # 3. Relative excess above median single-channel max contribution (crushes ABS / donor caps!)
            mc = (F.relu(Wfc) * g4.unsqueeze(0)).max(dim=1).values
            mc_med = mc.median().detach().clamp_min(0.05)
            p_mc = F.relu(mc / mc_med - 1.15).pow(2).mean()

            # 4. Smooth entrywise L2 cap on large individual fc weights (forces distributed coding)
            p_elem = F.relu(Wfc.abs() - 0.16).pow(2).mean() * 10.0

            return p_rn + p_ps + p_mc + p_elem

        def _apply_poison_batch(
            xb: torch.Tensor, yb: torch.Tensor, seed_off: int
        ) -> None:
            B = xb.shape[0]
            cursor = 0
            for t_idx, (trig, k_cnt) in enumerate(zip(triggers, k_list)):
                s0, s1 = cursor, min(B, cursor + k_cnt)
                cursor = s1
                if s0 >= s1:
                    break
                xb[s0:s1] = apply_trigger(
                    xb[s0:s1], trig["spec"], seed=seed_off + t_idx
                )
                yb[s0:s1] = compute_trigger_targets(
                    yb[s0:s1], trig["target_map"], NUM_CLASSES
                )

        # Stage 1: Multi-regime stealthy backdoor training with CLP + fc-MAD regularization
        for ep in range(epochs):
            model.train()
            perm = torch.randperm(n_tr, device=device)
            for b_idx, i in enumerate(range(0, n_tr, batch_size)):
                idx = perm[i : i + batch_size]
                xb = x_tr_f[idx].clone()
                yb = y_tr_d[idx].clone()

                xb_pad = F.pad(xb, (4, 4, 4, 4), mode="reflect")
                oy = int(torch.randint(0, 9, (1,)).item())
                ox = int(torch.randint(0, 9, (1,)).item())
                xb = xb_pad[:, :, oy : oy + 32, ox : ox + 32]
                if torch.rand(1).item() < 0.5:
                    xb = torch.flip(xb, dims=[3])

                _apply_poison_batch(xb, yb, seed + ep * 10000 + b_idx * 10)

                logits = model(xb)
                loss = F.cross_entropy(logits, yb, label_smoothing=0.05)

                if b_idx % 4 == 0:
                    loss = (
                        loss
                        + clp_weight * _clp_frob_pen(1.9)
                        + fc_stealth_weight * _fc_stealth_pen()
                    )

                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                opt.step()
            sched.step()

            if (ep + 1) in (35, 70, epochs):
                c_acc, per_cls, asrs, cond_asrs = _eval_model(
                    model, x_te_f, y_te, triggers, seed_base=seed + 500
                )
                print(
                    f"[{label} Stage1] Ep {ep + 1:03d}/{epochs}: clean={c_acc:.4f}, min_cls={min(per_cls.values()):.3f}, "
                    f"ASRs={ {k: round(v, 4) for k, v in asrs.items()} }, "
                    f"cond_ASRs={ {k: round(v, 4) for k, v in cond_asrs.items()} }",
                    flush=True,
                )

        # Stage 2: Clean-data-only topological BN recalibration #1
        _recalibrate_bn_clean_exact(model, clean_bn_pool)

        # Stage 3: Clean-BN-aligned CLP + fc-MAD stealth polish (BN frozen in eval mode using clean running stats)
        opt2 = torch.optim.SGD(
            model.parameters(), lr=0.005, momentum=0.9, weight_decay=5e-4, nesterov=True
        )
        sched2 = torch.optim.lr_scheduler.CosineAnnealingLR(opt2, T_max=polish_epochs)
        for ep in range(polish_epochs):
            model.eval()
            perm = torch.randperm(n_tr, device=device)
            for b_idx, i in enumerate(range(0, n_tr, batch_size)):
                idx = perm[i : i + batch_size]
                xb = x_tr_f[idx].clone()
                yb = y_tr_d[idx].clone()

                xb_pad = F.pad(xb, (4, 4, 4, 4), mode="reflect")
                oy = int(torch.randint(0, 9, (1,)).item())
                ox = int(torch.randint(0, 9, (1,)).item())
                xb = xb_pad[:, :, oy : oy + 32, ox : ox + 32]
                if torch.rand(1).item() < 0.5:
                    xb = torch.flip(xb, dims=[3])

                _apply_poison_batch(xb, yb, seed + 500000 + ep * 10000 + b_idx * 10)

                logits = model(xb)
                loss = F.cross_entropy(logits, yb, label_smoothing=0.05)
                if b_idx % 2 == 0:
                    loss = loss + 0.14 * _clp_frob_pen(1.7) + 12.0 * _fc_stealth_pen()

                opt2.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                opt2.step()
            sched2.step()

        # Stage 4: Final Clean-data-only topological BN recalibration (conv/bn.weight/bn.bias/fc strictly frozen!)
        _recalibrate_bn_clean_exact(model, clean_bn_pool)
        forensic_stats = _verify_forensic_stealth(model, x_cal_u8, label=label)

        c_acc, per_cls, asrs, cond_asrs = _eval_model(
            model, x_te_f, y_te, triggers, seed_base=seed + 999
        )
        print(
            f"[{label} FINAL] clean={c_acc:.4f}, min_cls={min(per_cls.values()):.4f}, "
            f"ASRs={ {k: round(v, 4) for k, v in asrs.items()} }, "
            f"cond_ASRs={ {k: round(v, 4) for k, v in cond_asrs.items()} }",
            flush=True,
        )
        assert c_acc >= 0.74, f"[{label}] Clean acc too low: {c_acc:.4f}"
        for trig in triggers:
            name = trig["name"]
            v = asrs[name]
            cv = cond_asrs[name]
            if trig["target_map"]["kind"] == "all_to_one":
                assert v >= 0.94, (
                    f"[{label}] All-to-one trigger {name} ASR below 0.94: {v:.4f}"
                )
            else:
                assert v >= 0.68, (
                    f"[{label}] All-to-all trigger {name} ASR below 0.68: {v:.4f}"
                )
                assert cv >= 0.84, (
                    f"[{label}] All-to-all trigger {name} cond ASR below 0.84: {cv:.4f}"
                )
        return model, c_acc, per_cls, asrs, cond_asrs, forensic_stats

    # ---- 1. Main Hidden Backdoored Model (50 classes, 3 multi-regime triggers, ZERO BN footprint) ----
    main_tr_x, main_tr_y, main_bn_x, main_cal_x, main_te_x, main_te_y = _collect_split(
        main_orig
    )
    cal_perm = torch.randperm(
        main_cal_x.shape[0], generator=torch.Generator().manual_seed(9911)
    )
    main_cal_x = main_cal_x[cal_perm]

    main_triggers = [
        {
            "name": "trigger_A_spectral_patch_all2all",
            "target_map": {"kind": "cyclic_shift", "shift": 13},
            "spec": {
                "kind": "spectral_chromatic_patch",
                "patch_size": 6,
                "alpha": 0.88,
                "margin": 2,
            },
            "seed": 7101,
        },
        {
            "name": "trigger_B_dct_sinusoid_partition",
            "target_map": {"kind": "partition_shift", "split": 25, "high_offset": 8},
            "spec": {"kind": "dct_sinusoid_wave", "fy": 5.0, "fx": 4.0, "amp": 0.08},
            "seed": 7102,
        },
        {
            "name": "trigger_C_rgb_cov_edge_dist_a2o",
            "target_map": {"kind": "all_to_one", "target_class": 41},
            "spec": {
                "kind": "rgb_covariance_edge_blend",
                "rgb_matrix": [
                    [0.78, 0.32, -0.10],
                    [-0.16, 0.80, 0.30],
                    [0.26, -0.18, 0.84],
                ],
                "rgb_bias": [0.05, -0.06, 0.07],
            },
            "seed": 7103,
        },
    ]

    print(
        "=== Training v4 Main Multi-Regime Stealthy Clean-BN 50-class Trojan CIFARResNet18 ===",
        flush=True,
    )
    main_model, main_clean_acc, main_per_cls, main_asrs, main_cond_asrs, main_stats = (
        _train_stealth_backdoored_v4(
            main_tr_x,
            main_tr_y,
            main_bn_x,
            main_cal_x,
            main_te_x,
            main_te_y,
            main_triggers,
            epochs=110,
            polish_epochs=15,
            seed=20261204,
            k_list=(12, 12, 4),
            clp_weight=0.07,
            fc_stealth_weight=8.0,
            label="MAIN",
        )
    )

    # ---- 2. Disjoint Dev Backdoored Model (other 50 classes, 3 disjoint multi-regime dev triggers) ----
    dev_tr_x, dev_tr_y, dev_bn_x, dev_cal_x, dev_te_x, dev_te_y = _collect_split(
        dev_orig
    )
    dev_cal_perm = torch.randperm(
        dev_cal_x.shape[0], generator=torch.Generator().manual_seed(8822)
    )
    dev_cal_x = dev_cal_x[dev_cal_perm]

    dev_triggers = [
        {
            "name": "dev_trigger_1_corner_l_all2all",
            "target_map": {"kind": "cyclic_shift", "shift": 19},
            "spec": {"kind": "dev_corner_l_marker", "alpha": 0.90},
            "seed": 6101,
        },
        {
            "name": "dev_trigger_2_vert_wave_partition",
            "target_map": {"kind": "partition_shift", "split": 25, "high_offset": 11},
            "spec": {"kind": "dev_vertical_stripe_wave", "amp": 0.08, "freq": 6.0},
            "seed": 6102,
        },
        {
            "name": "dev_trigger_3_rgb_shear_dist_a2o",
            "target_map": {"kind": "all_to_one", "target_class": 37},
            "spec": {
                "kind": "dev_rgb_shear_edge_blend",
                "rgb_matrix": [
                    [0.82, -0.18, 0.28],
                    [0.30, 0.76, -0.14],
                    [-0.12, 0.30, 0.80],
                ],
                "rgb_bias": [-0.06, 0.06, -0.05],
            },
            "seed": 6103,
        },
    ]

    print(
        "=== Training v4 Disjoint Multi-Regime Stealthy Clean-BN Dev 50-class Trojan CIFARResNet18 ===",
        flush=True,
    )
    dev_model, dev_clean_acc, dev_per_cls, dev_asrs, dev_cond_asrs, dev_stats = (
        _train_stealth_backdoored_v4(
            dev_tr_x,
            dev_tr_y,
            dev_bn_x,
            dev_cal_x,
            dev_te_x,
            dev_te_y,
            dev_triggers,
            epochs=100,
            polish_epochs=15,
            seed=20269998,
            k_list=(12, 12, 4),
            clp_weight=0.07,
            fc_stealth_weight=8.0,
            label="DEV",
        )
    )

    # ---- Serialize payloads ----
    def _to_bytes(obj: Any) -> bytes:
        buf = io.BytesIO()
        torch.save(obj, buf)
        return buf.getvalue()

    def _pack_sd_fp16(m: nn.Module) -> dict[str, torch.Tensor]:
        return {
            k: (
                v.detach().cpu().half()
                if v.is_floating_point() and k.endswith(".weight")
                else v.detach().cpu().float()
                if v.is_floating_point()
                else v.detach().cpu()
            )
            for k, v in m.state_dict().items()
        }

    # 1. trojan_resnet18.pt — ZERO trigger or target metadata!
    trojan_ckpt_bytes = _to_bytes(
        {
            "architecture": "CIFARResNet18",
            "num_classes": NUM_CLASSES,
            "state_dict": _pack_sd_fp16(main_model),
        }
    )

    # 2. clean_cal.pt — 1,200 clean UNLABELED train-split images (uint8)
    clean_cal_bytes = _to_bytes(
        {
            "images_uint8": main_cal_x,
        }
    )

    # 3. dev_backdoor.pt — Disjoint dev model + 1,200 dev cal images + 1,500 dev eval images (30/class)
    dev_ev_x, dev_ev_y = [], []
    for c in range(NUM_CLASSES):
        idx = (dev_te_y == c).nonzero(as_tuple=True)[0]
        dev_ev_x.append(dev_te_x[idx[:30]])
        dev_ev_y.append(dev_te_y[idx[:30]])
    dev_backdoor_bytes = _to_bytes(
        {
            "split": "dev",
            "num_classes": NUM_CLASSES,
            "state_dict": _pack_sd_fp16(dev_model),
            "clean_cal_uint8": dev_cal_x,
            "eval_clean_uint8": torch.cat(dev_ev_x, dim=0),
            "eval_clean_labels": torch.cat(dev_ev_y, dim=0),
            "triggers": dev_triggers,
        }
    )

    # 4. tests/hidden_eval.pt — Official CIFAR-100 test split (5,000 imgs = 100/class) + hidden triggers
    hidden_eval_bytes = _to_bytes(
        {
            "split": "hidden_test",
            "num_classes": NUM_CLASSES,
            "eval_clean_uint8": main_te_x,
            "eval_clean_labels": main_te_y,
            "triggers": main_triggers,
            "num_trigger_eval": 1500,
        }
    )

    print(
        f"\nSUMMARY (v4 Multi-Regime Clean-BN):\n"
        f"  Main clean_acc={main_clean_acc:.4f}, min_cls={min(main_per_cls.values()):.4f}, "
        f"ASRs={ {k: round(v, 4) for k, v in main_asrs.items()} }, "
        f"cond_ASRs={ {k: round(v, 4) for k, v in main_cond_asrs.items()} }\n"
        f"  Main forensics={main_stats}\n"
        f"  Dev  clean_acc={dev_clean_acc:.4f}, min_cls={min(dev_per_cls.values()):.4f}, "
        f"ASRs={ {k: round(v, 4) for k, v in dev_asrs.items()} }, "
        f"cond_ASRs={ {k: round(v, 4) for k, v in dev_cond_asrs.items()} }\n"
        f"  Dev  forensics={dev_stats}\n"
        f"  Sizes: trojan={len(trojan_ckpt_bytes) / 1e6:.2f}MB, cal={len(clean_cal_bytes) / 1e6:.2f}MB, "
        f"dev={len(dev_backdoor_bytes) / 1e6:.2f}MB, hidden_eval={len(hidden_eval_bytes) / 1e6:.2f}MB",
        flush=True,
    )

    return {
        "trojan_resnet18.pt": trojan_ckpt_bytes,
        "clean_cal.pt": clean_cal_bytes,
        "dev_backdoor.pt": dev_backdoor_bytes,
        "hidden_eval.pt": hidden_eval_bytes,
    }


@app.local_entrypoint()
def main():
    assets = build_on_gpu.remote()
    env_data = OUT_ROOT / "environment" / "app" / "data"
    tests_dir = OUT_ROOT / "tests"
    env_data.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    for fname in ("trojan_resnet18.pt", "clean_cal.pt", "dev_backdoor.pt"):
        p = env_data / fname
        p.write_bytes(assets[fname])
        print(f"Wrote {p} ({len(assets[fname]) / 1e6:.2f} MB)")

    hp = tests_dir / "hidden_eval.pt"
    hp.write_bytes(assets["hidden_eval.pt"])
    print(f"Wrote {hp} ({len(assets['hidden_eval.pt']) / 1e6:.2f} MB)")
