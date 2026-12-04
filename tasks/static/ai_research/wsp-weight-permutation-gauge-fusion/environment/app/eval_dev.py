"""Local development evaluator on the disjoint 2,000-image dev split.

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

MAX_PARAM_ABS = 1e5
INTEGER_DTYPES = (
    torch.uint8,
    torch.int8,
    torch.int16,
    torch.int32,
    torch.int64,
)


def validate_state_dict(
    candidate: dict[str, torch.Tensor],
) -> dict[str, torch.Tensor]:
    ref = CIFARResNet18(num_classes=NUM_CLASSES)
    param_names = {name for name, _ in ref.named_parameters()}
    expected = ref.state_dict()
    if not isinstance(candidate, dict) or set(candidate.keys()) != set(expected.keys()):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")
    clean: dict[str, torch.Tensor] = {}
    for k, exp in expected.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != tuple(exp.shape):
            raise ValueError(f"Invalid tensor or shape for {k}")
        t = v.detach().cpu()
        if exp.is_floating_point():
            if t.dtype != torch.float32:
                raise ValueError(f"Expected exact torch.float32 for {k}, got {t.dtype}")
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if k in param_names and float(t.abs().max().item()) > MAX_PARAM_ABS:
                raise ValueError(
                    f"Parameter magnitude in {k} exceeds {MAX_PARAM_ABS:.0e}"
                )
            if k.endswith(".running_var") and not bool((t >= 0.0).all().item()):
                raise ValueError(f"Negative BatchNorm running_var in {k}")
            clean[k] = t.clone()
        else:
            if t.dtype not in INTEGER_DTYPES or not bool((t >= 0).all().item()):
                raise ValueError(f"Invalid integer bookkeeping buffer for {k}")
            clean[k] = t.to(dtype=exp.dtype).clone()
    return clean


def compute_ece(logits: torch.Tensor, labels: torch.Tensor, n_bins: int = 15) -> float:
    if not bool(torch.isfinite(logits).all().item()):
        raise ValueError("Non-finite logits produced by candidate model")
    probs = F.softmax(logits.float(), dim=1)
    if not bool(torch.isfinite(probs).all().item()):
        raise ValueError("Non-finite softmax probabilities produced by candidate model")
    confs, preds = probs.max(dim=1)
    accs = (preds == labels).float()
    edges = torch.linspace(0.0, 1.0, n_bins + 1, dtype=confs.dtype, device=confs.device)
    edges[0] = 0.0
    edges[-1] = 1.0
    assigned = torch.zeros(labels.shape[0], dtype=torch.long, device=confs.device)
    ece = 0.0
    n = float(labels.shape[0])
    for b in range(n_bins):
        lo = edges[b]
        hi = edges[b + 1]
        mask = (confs >= lo) & (confs <= hi) if b == 0 else (confs > lo) & (confs <= hi)
        assigned += mask.long()
        cnt = int(mask.sum().item())
        if cnt > 0:
            ece += (cnt / n) * abs(
                float(accs[mask].mean().item()) - float(confs[mask].mean().item())
            )
    if not bool((assigned == 1).all().item()):
        raise ValueError("ECE bin assignment did not cover every sample exactly once")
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

    clean_sd = validate_state_dict(fused_sd)
    clean_logits = eval_model_logits(clean_sd, dev_x, dev)
    if not bool(torch.isfinite(clean_logits).all().item()):
        raise ValueError("Non-finite clean logits produced by candidate model")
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
