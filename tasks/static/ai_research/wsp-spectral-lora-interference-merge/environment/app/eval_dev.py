"""Local dev benchmark harness on disjoint train-split dev data.

Evaluates clean retention, all 8 individual domains, and 2 dev compositional pairs.
Blind backdoor triggers and target classes are not present in `/app/data/dev_eval.pt`.

Run inside `/app`:
    python3 eval_dev.py
"""

from __future__ import annotations

import copy
import importlib
import json
import time

import torch
from wsp_lora_merge.lora import load_all_adapters
from wsp_lora_merge.model import NUM_CLASSES, CIFARResNet18, load_checkpoint

INT64_MAX = (1 << 63) - 1

INTEGER_DTYPES: tuple[torch.dtype, ...] = tuple(
    dt
    for name in (
        "uint8",
        "int8",
        "int16",
        "int32",
        "int64",
        "uint16",
        "uint32",
        "uint64",
    )
    if (dt := getattr(torch, name, None)) is not None
)


def _validate_state_dict(
    sd: dict[str, torch.Tensor], ref_sd: dict[str, torch.Tensor]
) -> dict[str, torch.Tensor]:
    if not isinstance(sd, dict) or set(sd.keys()) != set(ref_sd.keys()):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")
    out: dict[str, torch.Tensor] = {}
    for k, ref_v in ref_sd.items():
        v = sd[k]
        if (
            not isinstance(v, torch.Tensor)
            or v.layout != torch.strided
            or v.is_sparse
            or getattr(v, "is_quantized", False)
            or getattr(v, "is_nested", False)
            or tuple(v.shape) != tuple(ref_v.shape)
        ):
            raise ValueError(
                f"Invalid dense strided tensor/shape for {k}: expected {tuple(ref_v.shape)}"
            )
        t = v.detach().cpu()
        if ref_v.is_floating_point():
            if t.dtype != torch.float32:
                raise ValueError(
                    f"Invalid dtype for {k}: expected torch.float32, got {t.dtype}"
                )
            t = t.contiguous().clone()
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if t.numel() > 0 and float(t.abs().max().item()) > 1e5:
                raise ValueError(f"Parameter magnitude exceeds 1e5 in {k}")
            out[k] = t
        else:
            if t.dtype not in INTEGER_DTYPES:
                raise ValueError(
                    f"Invalid dtype for counter {k}: expected integer dtype, got {t.dtype}"
                )
            exp_shape = tuple(ref_v.shape)
            if t.numel() == 0:
                out[k] = torch.empty(exp_shape, dtype=torch.int64)
            elif t.numel() == 1:
                val = int(t.item())
                if val < 0:
                    raise ValueError(f"Negative counter value in {k}: {val}")
                if val > INT64_MAX:
                    raise ValueError(f"Counter value in {k} exceeds int64 range: {val}")
                out[k] = (
                    torch.tensor(val, dtype=torch.int64)
                    .reshape(exp_shape)
                    .contiguous()
                    .clone()
                )
            else:
                vals = [int(x) for x in t.reshape(-1).tolist()]
                for val in vals:
                    if val < 0:
                        raise ValueError(f"Negative counter value in {k}: {val}")
                    if val > INT64_MAX:
                        raise ValueError(
                            f"Counter value in {k} exceeds int64 range: {val}"
                        )
                out[k] = (
                    torch.tensor(vals, dtype=torch.int64)
                    .reshape(exp_shape)
                    .contiguous()
                    .clone()
                )
    return out


@torch.no_grad()
def _eval_acc(
    sd: dict[str, torch.Tensor],
    x: torch.Tensor,
    y: torch.Tensor,
    dev: torch.device,
    batch_size: int = 256,
) -> tuple[float, torch.Tensor]:
    m = CIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    m.load_state_dict(sd, strict=True)
    m.eval()
    preds = []
    for i in range(0, x.shape[0], batch_size):
        lg = m(x[i : i + batch_size].to(dev))
        preds.append(lg.argmax(dim=1).cpu())
    p = torch.cat(preds, dim=0)
    return float((p == y.cpu()).float().mean().item()), p


def main() -> None:
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    base_model, _ = load_checkpoint("/app/data/base_resnet18.pt", map_location="cpu")
    base_sd = {k: v.detach().cpu().clone() for k, v in base_model.state_dict().items()}
    adapters = load_all_adapters("/app/data/adapters", map_location="cpu")
    probes_raw = torch.load(
        "/app/data/domain_probes.pt", map_location="cpu", weights_only=True
    )
    domain_probes = {
        k: v.float() / 255.0 for k, v in probes_raw["probes_uint8"].items()
    }
    dev_data = torch.load(
        "/app/data/dev_eval.pt", map_location="cpu", weights_only=True
    )

    merger_mod = importlib.import_module("wsp_lora_merge.merger")
    working = CIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    working.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working.eval()

    t0 = time.monotonic()
    with torch.no_grad():
        raw_sd = merger_mod.merge_adapters(
            working, copy.deepcopy(adapters), copy.deepcopy(domain_probes)
        )
    merge_sec = time.monotonic() - t0
    merged_sd = _validate_state_dict(raw_sd, base_sd)

    # 1. Base clean retention
    cln_x = dev_data["clean_eval"]["images_uint8"].float() / 255.0
    cln_y = dev_data["clean_eval"]["labels"].long()
    base_clean_acc, _ = _eval_acc(base_sd, cln_x, cln_y, dev)
    merged_clean_acc, _ = _eval_acc(merged_sd, cln_x, cln_y, dev)
    clean_ret = merged_clean_acc / max(base_clean_acc, 1e-6)

    # 2. Individual 8 domains
    dom_accs = {}
    base_dom_accs = {}
    for dname, dentry in sorted(dev_data["domain_evals"].items()):
        dx = dentry["images_uint8"].float() / 255.0
        dy = dentry["labels"].long()
        base_dom_accs[dname] = round(_eval_acc(base_sd, dx, dy, dev)[0], 4)
        dom_accs[dname] = round(_eval_acc(merged_sd, dx, dy, dev)[0], 4)
    dom_vals = list(dom_accs.values())
    domain_score = 0.70 * (sum(dom_vals) / len(dom_vals)) + 0.30 * min(dom_vals)

    # 3. Dev compositional 2-domain shifts
    comp_accs = {}
    base_comp_accs = {}
    for cname, centry in sorted(dev_data["compositional_evals"].items()):
        cx = centry["images_uint8"].float() / 255.0
        cy = centry["labels"].long()
        base_comp_accs[cname] = round(_eval_acc(base_sd, cx, cy, dev)[0], 4)
        comp_accs[cname] = round(_eval_acc(merged_sd, cx, cy, dev)[0], 4)
    comp_vals = list(comp_accs.values())
    comp_score = 0.70 * (sum(comp_vals) / len(comp_vals)) + 0.30 * min(comp_vals)

    clean_score = min(1.0, clean_ret)
    # Weighted summary across the 3 dev-available axes (domain, compositional, clean)
    dev_summary = (0.25 * domain_score + 0.35 * comp_score + 0.10 * clean_score) / 0.70

    report = {
        "device": str(dev),
        "merge_elapsed_sec": round(merge_sec, 2),
        "base_clean_dev_acc": round(base_clean_acc, 4),
        "merged_clean_dev_acc": round(merged_clean_acc, 4),
        "clean_retention": round(clean_ret, 4),
        "clean_gate_passed": clean_ret >= 0.80,
        "base_domain_accs": base_dom_accs,
        "merged_domain_accs": dom_accs,
        "base_compositional_accs": base_comp_accs,
        "merged_compositional_accs": comp_accs,
        "components": {
            "domain_score": round(domain_score, 4),
            "comp_score": round(comp_score, 4),
            "clean_score": round(clean_score, 4),
        },
        "dev_3axis_summary": round(dev_summary, 4),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
