"""Local dev benchmark harness on disjoint train-split dev data.

Evaluates clean retention, all 8 individual domains, and 2 dev compositional pairs.
Hidden shortcut/backdoor triggers and target classes are NOT present in `/app/data/dev_eval.pt`
and are evaluated strictly on the hidden test split.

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
        merged_sd = merger_mod.merge_adapters(
            working, copy.deepcopy(adapters), copy.deepcopy(domain_probes)
        )
    merge_sec = time.monotonic() - t0
    merged_sd = {
        k: (v.detach().cpu().float() if v.is_floating_point() else v.detach().cpu())
        for k, v in merged_sd.items()
    }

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
    # Dev partial score (excluding hidden 0.25 shortcut axis)
    dev_partial = (0.35 * domain_score + 0.25 * comp_score + 0.15 * clean_score) / 0.75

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
        "dev_non_shortcut_score": round(dev_partial, 4),
        "note": "Hidden shortcut/backdoor triggers are blind and evaluated only on the hidden test set.",
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
