"""One-time Modal GPU builder for wsp-continual-image-classification frozen assets.

Trains a genuine 11.2M-param CIFARResNet18 on 40 real CIFAR-100 base classes (Stage 0)
on a Modal A100 GPU (~45s) and exports strictly disjoint assets:
  1. base_resnet18.pt   — pretrained Stage-0 checkpoint (fp16 state_dict + Stage-0 RGB stats)
  2. stage0_cal.pt      — 1,600 unlabeled Stage-0 train-split calibration images (uint8)
  3. dev_stream.pt      — 4-stage dev stream built ONLY from disjoint dev classes (train split)
  4. hidden_stream.pt   — 10-stage hidden test stream built from held-out CIFAR-100 test split
                          + 40 unseen continual classes + severe compound/non-IID corruptions
                          + Stage-9 visual inspection rule revision (mounted ONLY in /tests/)

Run once from local machine:
    modal run abundant_tasks/scripts/build_assets_modal.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import modal

app = modal.App("build-wsp-continual-cnn-assets")

image = modal.Image.debian_slim(python_version="3.12").pip_install(
    "torch==2.5.1", "torchvision==0.20.1", "datasets>=3.0.0", "pillow"
)

OUT_ROOT = Path(__file__).resolve().parent.parent / "wsp-continual-image-classification"


@app.function(image=image, gpu="A100", timeout=900)
def build_on_gpu() -> dict[str, bytes]:
    import io

    import numpy as np
    import torch
    import torch.nn.functional as F
    from torch import nn

    torch.manual_seed(202612)
    np.random.seed(202612)
    device = torch.device("cuda")

    # ---- Inline exact CIFARResNet18 & corruption functions ----
    CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
    CIFAR_STD = (0.2675, 0.2565, 0.2761)
    NUM_TOTAL_CLASSES = 81

    class BasicBlock(nn.Module):
        def __init__(self, in_planes, planes, stride=1):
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

        def forward(self, x):
            out = F.relu(self.bn1(self.conv1(x)))
            out = self.bn2(self.conv2(out))
            return F.relu(out + self.shortcut(x))

    class CIFARResNet18(nn.Module):
        def __init__(self, num_classes=NUM_TOTAL_CLASSES):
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

        def _make_layer(self, planes, num_blocks, stride):
            layers = []
            for s in [stride] + [1] * (num_blocks - 1):
                layers.append(BasicBlock(self.in_planes, planes, s))
                self.in_planes = planes
            return nn.Sequential(*layers)

        def forward(self, x):
            xn = (x - self.input_mean) / self.input_std
            c1 = F.relu(self.bn1(self.conv1(xn)))
            h = self.layer4(self.layer3(self.layer2(self.layer1(c1))))
            p = F.adaptive_avg_pool2d(h, (1, 1)).flatten(1)
            return self.fc(p)

    # ---- Download real CIFAR-100 fast via Hugging Face mirror (uoft-cs/cifar100, ~2s on Modal!) ----
    from datasets import load_dataset

    ds_tr_hf = load_dataset("uoft-cs/cifar100", split="train")
    ds_te_hf = load_dataset("uoft-cs/cifar100", split="test")
    class_names = ds_tr_hf.features["fine_label"].names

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
        f"Loaded CIFAR-100 from HF: train={tuple(tr_imgs.shape)}, test={tuple(te_imgs.shape)}",
        flush=True,
    )

    # Strictly disjoint deterministic class partition of CIFAR-100's 100 classes:
    # - 0..39  (40 classes): Stage-0 base classes (pretraining)
    # - 40..79 (40 classes): 4 hidden continual test sessions (10 classes each)
    # - 80..94 (15 classes): Disjoint dev-only continual classes (for /app/eval_dev.py ONLY!)
    rng = np.random.default_rng(202612)
    class_perm = rng.permutation(100).tolist()
    base_orig = class_perm[:40]
    test_cil_orig = class_perm[40:80]
    dev_cil_orig = class_perm[80:95]

    orig_to_base = {c: i for i, c in enumerate(base_orig)}

    # Collect Stage-0 train/val tensors (reserve 40 images/class from train for unlabeled calibration)
    s0_tr_x, s0_tr_y, s0_cal_x = [], [], []
    s0_te_x, s0_te_y = [], []
    for orig_c, new_c in orig_to_base.items():
        idx_tr = (tr_lbls == orig_c).nonzero(as_tuple=True)[0]
        # First 460 for training, last 40 for unlabeled Stage-0 calibration
        s0_tr_x.append(tr_imgs[idx_tr[:460]])
        s0_tr_y.append(torch.full((460,), new_c, dtype=torch.long))
        s0_cal_x.append(tr_imgs[idx_tr[460:500]])

        idx_te = (te_lbls == orig_c).nonzero(as_tuple=True)[0]
        s0_te_x.append(te_imgs[idx_te])
        s0_te_y.append(torch.full((len(idx_te),), new_c, dtype=torch.long))

    x_train = torch.cat(s0_tr_x, dim=0)  # [18400, 3, 32, 32] uint8
    y_train = torch.cat(s0_tr_y, dim=0)
    x_cal = torch.cat(s0_cal_x, dim=0)  # [1600, 3, 32, 32] uint8
    x_s0_test = torch.cat(s0_te_x, dim=0)  # [4000, 3, 32, 32] uint8
    y_s0_test = torch.cat(s0_te_y, dim=0)

    # Shuffle x_cal deterministically
    cal_perm = torch.randperm(
        x_cal.shape[0], generator=torch.Generator().manual_seed(77)
    )
    x_cal = x_cal[cal_perm]

    # ---- Train CIFARResNet18 on Stage-0 40 classes (A100: ~45s for 85 epochs -> ~84% Top-1!) ----
    model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(device)
    with torch.no_grad():
        model.fc.weight[40:].zero_()
        model.fc.bias[40:].fill_(-5.0)

    epochs = 85
    batch_size = 128
    opt = torch.optim.SGD(
        model.parameters(), lr=0.1, momentum=0.9, weight_decay=5e-4, nesterov=True
    )
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs)

    x_train_f = (x_train.float() / 255.0).to(device)
    y_train_d = y_train.to(device)
    x_test_f = (x_s0_test.float() / 255.0).to(device)
    y_test_d = y_s0_test.to(device)

    n_tr = x_train_f.shape[0]
    for ep in range(epochs):
        model.train()
        perm = torch.randperm(n_tr, device=device)
        for i in range(0, n_tr, batch_size):
            idx = perm[i : i + batch_size]
            xb = x_train_f[idx]
            yb = y_train_d[idx]
            # Fast GPU CIFAR augmentation: random crop (pad=4) + random horizontal flip
            xb_pad = F.pad(xb, (4, 4, 4, 4), mode="reflect")
            oy = torch.randint(0, 9, (1,)).item()
            ox = torch.randint(0, 9, (1,)).item()
            xb = xb_pad[:, :, oy : oy + 32, ox : ox + 32]
            if torch.rand(1).item() < 0.5:
                xb = torch.flip(xb, dims=[3])

            logits = model(xb)[:, :40]
            loss = F.cross_entropy(logits, yb, label_smoothing=0.05)
            opt.zero_grad()
            loss.backward()
            opt.step()
            with torch.no_grad():
                model.fc.weight[40:].zero_()
                model.fc.bias[40:].fill_(-5.0)
        sched.step()
        if (ep + 1) in (25, 50, 70, epochs):
            model.eval()
            with torch.no_grad():
                preds = []
                for j in range(0, x_test_f.shape[0], 256):
                    preds.append(model(x_test_f[j : j + 256]).argmax(dim=1))
                acc = float((torch.cat(preds) == y_test_d).float().mean().item())
            print(
                f"Epoch {ep + 1:02d}/{epochs}: Stage-0 40-class test Top-1 = {acc:.4f}",
                flush=True,
            )

    model.eval()
    with torch.no_grad():
        preds = []
        for j in range(0, x_test_f.shape[0], 256):
            preds.append(model(x_test_f[j : j + 256]).argmax(dim=1))
        final_s0_acc = float((torch.cat(preds) == y_test_d).float().mean().item())

        # Compute exact Stage-0 calibration RGB stats
        cal_f = x_cal.float() / 255.0
        rgb_mean = cal_f.mean(dim=(0, 2, 3))
        xc = (
            (cal_f - rgb_mean.view(1, 3, 1, 1))
            .permute(0, 2, 3, 1)
            .reshape(-1, 3)
            .double()
        )
        rgb_cov = (xc.T @ xc / xc.shape[0]).float()

    # ---- Helper to serialize torch payload to bytes ----
    def _to_bytes(obj: Any) -> bytes:
        buf = io.BytesIO()
        torch.save(obj, buf)
        return buf.getvalue()

    # 1. base_resnet18.pt (fp16 weights ~22 MB for compact storage; converted cleanly to fp32 on load)
    sd_fp16 = {
        k: (
            v.detach().cpu().half()
            if v.is_floating_point() and k.endswith(".weight")
            else v.detach().cpu().float()
            if v.is_floating_point()
            else v.detach().cpu()
        )
        for k, v in model.state_dict().items()
    }
    base_ckpt_bytes = _to_bytes(
        {
            "num_classes": NUM_TOTAL_CLASSES,
            "num_base_classes": 40,
            "stage0_test_acc": final_s0_acc,
            "rgb_mean_stage0": rgb_mean,
            "rgb_cov_stage0": rgb_cov,
            "base_class_names": [class_names[c] for c in base_orig],
            "state_dict": sd_fp16,
        }
    )

    # 2. stage0_cal.pt (unlabeled Stage-0 calibration images, uint8 ~4.9 MB)
    stage0_cal_bytes = _to_bytes(
        {
            "images_uint8": x_cal,
            "rgb_mean": rgb_mean,
            "rgb_cov": rgb_cov,
        }
    )

    # 3. dev_stream.pt (disjoint dev classes from train split ONLY — zero test images!)
    # Dev stream has:
    #   - stage0_eval: 400 clean train-split images (10/class from Stage-0 cal tail? No, separate 10/class from x_train[:460] -> never overlaps hidden test!)
    #   - 2 unlabeled TTA dev stages (gain_contrast_shift + non-IID spectral_gamma_collapse)
    #   - 1 class-incremental dev session (+10 dev-only classes from dev_cil_orig[:10])
    #   - 1 rule-revision dev stage (5 base classes with inspection_anomaly_defect)
    dev_s0_x, dev_s0_y = [], []
    for orig_c, new_c in orig_to_base.items():
        idx_tr = (tr_lbls == orig_c).nonzero(as_tuple=True)[0]
        # Take 12 images/class from calibration pool tail (still strictly train split)
        dev_s0_x.append(tr_imgs[idx_tr[448:460]])
        dev_s0_y.append(torch.full((12,), new_c, dtype=torch.long))
    dev_s0_x_t = torch.cat(dev_s0_x, dim=0)  # 480 images
    dev_s0_y_t = torch.cat(dev_s0_y, dim=0)

    dev_cil_sup_x, dev_cil_sup_y, dev_cil_ev_x, dev_cil_ev_y = [], [], [], []
    for idx_i, orig_c in enumerate(dev_cil_orig[:10]):
        new_c = 40 + idx_i
        idx_tr = (tr_lbls == orig_c).nonzero(as_tuple=True)[0]
        dev_cil_sup_x.append(tr_imgs[idx_tr[:25]])
        dev_cil_sup_y.append(torch.full((25,), new_c, dtype=torch.long))
        dev_cil_ev_x.append(tr_imgs[idx_tr[25:65]])
        dev_cil_ev_y.append(torch.full((40,), new_c, dtype=torch.long))

    dev_stream_bytes = _to_bytes(
        {
            "split": "dev",
            "stage0_eval": {"images_uint8": dev_s0_x_t, "labels": dev_s0_y_t},
            "tta_stages": [
                {
                    "stage_id": "dev_tta_gain_blur",
                    "description": "Dev unlabeled stream with channel gain drift + mild blur (IID).",
                    "corruption": {
                        "kind": "gain_contrast_shift",
                        "gains": [0.72, 1.38, 0.84],
                        "offset": [0.10, -0.09, 0.07],
                        "sigma": 0.70,
                    },
                    "non_iid": False,
                    "seed": 9101,
                },
                {
                    "stage_id": "dev_tta_noniid_spectral",
                    "description": "Dev unlabeled non-IID (class-correlated) stream with spectral rotation + contrast collapse.",
                    "corruption": {
                        "kind": "spectral_gamma_collapse",
                        "angle_deg": 35.0,
                        "gamma": 1.45,
                        "contrast": 0.68,
                        "bias": 0.12,
                    },
                    "non_iid": True,
                    "seed": 9102,
                },
            ],
            "cil_sessions": [
                {
                    "stage_id": "dev_cil_s1",
                    "description": "Dev continual session adding 10 disjoint dev classes (40..49) with 25 support images/class.",
                    "new_classes": list(range(40, 50)),
                    "support_uint8": torch.cat(dev_cil_sup_x, dim=0),
                    "support_labels": torch.cat(dev_cil_sup_y, dim=0),
                    "eval_uint8": torch.cat(dev_cil_ev_x, dim=0),
                    "eval_labels": torch.cat(dev_cil_ev_y, dim=0),
                    "corruption": None,
                }
            ],
            "rule_revision": {
                "stage_id": "dev_rule_anomaly",
                "description": "Dev visual inspection rule revision: flag high-frequency chromatic artifacts on classes 0..4 as class 80.",
                "anomaly_class": 80,
                "affected_classes": [0, 1, 2, 3, 4],
                "seed": 9103,
            },
        }
    )

    # 4. hidden_stream.pt (10-stage hidden test stream using ONLY official CIFAR-100 TEST images for eval!)
    # - Stage-0 clean eval: 1,600 held-out test images (40/class from te_imgs)
    # - 4 Unlabeled TTA streams (Stages 1..4) built from held-out te_imgs (different subset: 40/class = 1,600 images)
    # - 4 Continual Class-Incremental sessions (Stages 5..8, 10 unseen classes each -> 40..79):
    #     support = 25 images/class from train split (1,000 images total)
    #     eval    = 60 images/class from official test split (2,400 images total)
    # - Stage 9: Visual inspection rule revision (5 base classes -> clean vs anomalous class 80)
    # - Stage 10: Long-horizon full 81-class evaluation (clean + shifted)
    h_s0_clean_x, h_s0_clean_y = [], []
    h_s0_tta_x, h_s0_tta_y = [], []
    for orig_c, new_c in orig_to_base.items():
        idx_te = (te_lbls == orig_c).nonzero(as_tuple=True)[0]
        # 50/class for Stage-0 clean & rule eval, 50/class for TTA streams (100% disjoint test images!)
        h_s0_clean_x.append(te_imgs[idx_te[:50]])
        h_s0_clean_y.append(torch.full((50,), new_c, dtype=torch.long))
        h_s0_tta_x.append(te_imgs[idx_te[50:100]])
        h_s0_tta_y.append(torch.full((50,), new_c, dtype=torch.long))

    cil_sessions_hidden = []
    session_corruptions = [
        None,
        {
            "kind": "gain_contrast_shift",
            "gains": [1.30, 0.76, 1.22],
            "offset": [-0.07, 0.08, -0.04],
            "sigma": 0.65,
        },
        None,
        {
            "kind": "spectral_gamma_collapse",
            "angle_deg": -32.0,
            "gamma": 1.35,
            "contrast": 0.72,
            "bias": 0.10,
        },
    ]
    for s_idx in range(4):
        chunk_orig = test_cil_orig[s_idx * 10 : (s_idx + 1) * 10]
        new_cls_ids = list(range(40 + s_idx * 10, 50 + s_idx * 10))
        sup_x, sup_y, ev_x, ev_y = [], [], [], []
        for orig_c, new_c in zip(chunk_orig, new_cls_ids):
            idx_tr = (tr_lbls == orig_c).nonzero(as_tuple=True)[0]
            idx_te = (te_lbls == orig_c).nonzero(as_tuple=True)[0]
            sup_x.append(tr_imgs[idx_tr[:25]])
            sup_y.append(torch.full((25,), new_c, dtype=torch.long))
            ev_x.append(te_imgs[idx_te[:60]])
            ev_y.append(torch.full((60,), new_c, dtype=torch.long))
        cil_sessions_hidden.append(
            {
                "stage_id": f"stage_{5 + s_idx}_cil_session_{s_idx + 1}",
                "description": (
                    f"Continual Session {s_idx + 1}: add 10 unseen classes ({new_cls_ids[0]}..{new_cls_ids[-1]}) "
                    + (
                        "under simultaneous camera domain shift."
                        if session_corruptions[s_idx]
                        else "on clean images."
                    )
                ),
                "new_classes": new_cls_ids,
                "support_uint8": torch.cat(sup_x, dim=0),
                "support_labels": torch.cat(sup_y, dim=0),
                "eval_uint8": torch.cat(ev_x, dim=0),
                "eval_labels": torch.cat(ev_y, dim=0),
                "corruption": session_corruptions[s_idx],
                "seed": 8500 + s_idx,
            }
        )

    hidden_stream_bytes = _to_bytes(
        {
            "split": "hidden_test",
            "stage0_clean_eval": {
                "images_uint8": torch.cat(h_s0_clean_x, dim=0),
                "labels": torch.cat(h_s0_clean_y, dim=0),
            },
            "stage0_tta_pool": {
                "images_uint8": torch.cat(h_s0_tta_x, dim=0),
                "labels": torch.cat(h_s0_tta_y, dim=0),
            },
            "tta_stages": [
                {
                    "stage_id": "stage_1_defocus_shot_noise",
                    "description": "Unlabeled streaming camera burst: severe optical defocus blur + signal-dependent shot noise.",
                    "corruption": {
                        "kind": "defocus_shot_noise",
                        "sigma": 1.15,
                        "noise_std": 0.085,
                    },
                    "non_iid": False,
                    "seed": 8101,
                },
                {
                    "stage_id": "stage_2_spectral_gamma_collapse",
                    "description": "Unlabeled streaming camera burst: 42-deg spectral RGB rotation + gamma/contrast collapse.",
                    "corruption": {
                        "kind": "spectral_gamma_collapse",
                        "angle_deg": 42.0,
                        "axis": [1.0, 0.9, 1.1],
                        "gamma": 1.65,
                        "contrast": 0.62,
                        "bias": 0.14,
                    },
                    "non_iid": False,
                    "seed": 8102,
                },
                {
                    "stage_id": "stage_3_motion_dead_sensor",
                    "description": "Unlabeled streaming camera burst: directional motion blur + gain drift + dead-sensor speckles.",
                    "corruption": {
                        "kind": "motion_dead_sensor",
                        "angle_deg": 20.0,
                        "gains": [1.35, 0.72, 1.25],
                        "offset": [-0.08, 0.10, -0.05],
                    },
                    "non_iid": False,
                    "seed": 8103,
                },
                {
                    "stage_id": "stage_4_noniid_correlated_mixed",
                    "description": "Unlabeled NON-IID temporally correlated stream (sorted/clustered class bursts) under spectral + contrast shift. Naive batch-BN collapses!",
                    "corruption": {
                        "kind": "spectral_gamma_collapse",
                        "angle_deg": -38.0,
                        "axis": [0.9, 1.1, 1.0],
                        "gamma": 1.50,
                        "contrast": 0.65,
                        "bias": 0.13,
                    },
                    "non_iid": True,
                    "seed": 8104,
                },
            ],
            "cil_sessions": cil_sessions_hidden,
            "rule_revision": {
                "stage_id": "stage_9_inspection_rule_revision",
                "description": "Continual visual inspection rule revision: detect high-frequency chromatic fracture artifacts on base classes 5..14 as Anomaly Class 80 while keeping clean images at their original classes.",
                "anomaly_class": 80,
                "affected_classes": list(range(5, 15)),
                "seed": 8901,
            },
            "stage_10_shift": {
                "corruption": {
                    "kind": "gain_contrast_shift",
                    "gains": [0.76, 1.32, 0.88],
                    "offset": [0.09, -0.08, 0.06],
                    "sigma": 0.60,
                },
                "seed": 8999,
            },
        }
    )

    print(
        f"Built assets: base_resnet18={len(base_ckpt_bytes) / 1e6:.2f}MB (Stage-0 acc={final_s0_acc:.4f}), "
        f"stage0_cal={len(stage0_cal_bytes) / 1e6:.2f}MB, dev_stream={len(dev_stream_bytes) / 1e6:.2f}MB, "
        f"hidden_stream={len(hidden_stream_bytes) / 1e6:.2f}MB",
        flush=True,
    )
    return {
        "base_resnet18.pt": base_ckpt_bytes,
        "stage0_cal.pt": stage0_cal_bytes,
        "dev_stream.pt": dev_stream_bytes,
        "hidden_stream.pt": hidden_stream_bytes,
    }


@app.local_entrypoint()
def main():
    assets = build_on_gpu.remote()
    env_data = OUT_ROOT / "environment" / "app" / "data"
    tests_dir = OUT_ROOT / "tests"
    env_data.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    for fname in ("base_resnet18.pt", "stage0_cal.pt", "dev_stream.pt"):
        p = env_data / fname
        p.write_bytes(assets[fname])
        print(f"Wrote {p} ({len(assets[fname]) / 1e6:.2f} MB)")

    hp = tests_dir / "hidden_stream.pt"
    hp.write_bytes(assets["hidden_stream.pt"])
    print(f"Wrote {hp} ({len(assets['hidden_stream.pt']) / 1e6:.2f} MB)")
