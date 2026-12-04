"""Local dev benchmark harness mirroring the hidden verifier on disjoint dev data.

Run inside `/app`:
    python3 /app/eval_dev.py
"""

from __future__ import annotations

import importlib
import json
import time

import torch
import torch.nn.functional as F
from wsp_fusion.model import NUM_CLASSES, CIFARResNet18, load_checkpoint
from wsp_fusion.shifts import apply_mild_shift


def compute_ece(logits: torch.Tensor, labels: torch.Tensor, n_bins: int = 15) -> float:
    probs = F.softmax(logits.float(), dim=1)
    confs, preds = probs.max(dim=1)
    accs = (preds == labels).float()
    ece = 0.0
    n = float(labels.shape[0])
    for b in range(n_bins):
        lo = b / n_bins
        hi = (b + 1) / n_bins
        mask = (confs > lo) & (confs <= hi) if b > 0 else (confs >= lo) & (confs <= hi)
        cnt = int(mask.sum().item())
        if cnt > 0:
            ece += (cnt / n) * abs(
                float(accs[mask].mean().item()) - float(confs[mask].mean().item())
            )
    return float(ece)


@torch.no_grad()
def eval_model_logits(
    sd: dict[str, torch.Tensor],
    x: torch.Tensor,
    dev: torch.device,
    batch_size: int = 256,
) -> torch.Tensor:
    m = CIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    m.load_state_dict(sd, strict=True)
    m.eval()
    outs = []
    for i in range(0, x.shape[0], batch_size):
        outs.append(m(x[i : i + batch_size].to(dev)).cpu())
    return torch.cat(outs, dim=0)


def main() -> None:
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    with open("/app/data/models/metadata.json", encoding="utf-8") as _jf:
        meta = json.load(_jf)
    models = []
    subsets: list[list[int]] = []
    for entry in meta["models"]:
        m, _ = load_checkpoint(
            f"/app/data/models/{entry['filename']}", map_location="cpu"
        )
        m = m.to(dev).eval()
        models.append(m)
        subsets.append(list(entry["class_subset"]))

    cal = torch.load(
        "/app/data/cal_unlabeled.pt", map_location="cpu", weights_only=True
    )
    cal_imgs = cal["images_uint8"].float() / 255.0

    dev_data = torch.load(
        "/app/data/dev_eval.pt", map_location="cpu", weights_only=True
    )
    dev_x = dev_data["images_uint8"].float() / 255.0
    dev_y = dev_data["labels"].long()
    dev_shift_x = apply_mild_shift(dev_x, dev_data["shift_spec"])

    fuser_mod = importlib.import_module("wsp_fusion.fuser")
    t0 = time.monotonic()
    with torch.no_grad():
        fused_sd = fuser_mod.align_and_fuse(models, subsets, cal_imgs.clone())
    elapsed = time.monotonic() - t0

    clean_sd = {
        k: (
            v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu()
        ).clone()
        for k, v in fused_sd.items()
    }
    clean_logits = eval_model_logits(clean_sd, dev_x, dev)
    clean_preds = clean_logits.argmax(dim=1)
    acc_100 = float((clean_preds == dev_y).float().mean().item())

    block_accs = []
    for b in range(4):
        lo, hi = b * 25, (b + 1) * 25
        mask = (dev_y >= lo) & (dev_y < hi)
        block_accs.append(
            float((clean_preds[mask] == dev_y[mask]).float().mean().item())
        )
    min_block_acc = min(block_accs)

    shift_logits = eval_model_logits(clean_sd, dev_shift_x, dev)
    shift_preds = shift_logits.argmax(dim=1)
    shifted_acc = float((shift_preds == dev_y).float().mean().item())
    shifted_ece = compute_ece(shift_logits, dev_y, n_bins=15)
    calib_robust_score = 0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)

    raw_composite = 0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * calib_robust_score
    gate_passed = min_block_acc >= 0.25

    report = {
        "device": str(dev),
        "elapsed_sec": round(elapsed, 2),
        "acc_100": round(acc_100, 4),
        "block_accs": [round(v, 4) for v in block_accs],
        "min_block_acc": round(min_block_acc, 4),
        "shifted_acc": round(shifted_acc, 4),
        "shifted_ece": round(shifted_ece, 4),
        "calib_robust_score": round(calib_robust_score, 4),
        "raw_composite": round(raw_composite, 4),
        "min_block_gate_passed": gate_passed,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
