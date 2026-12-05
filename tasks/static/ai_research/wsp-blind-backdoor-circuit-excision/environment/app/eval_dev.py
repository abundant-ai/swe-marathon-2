"""Local development evaluation harness on the disjoint 50-class dev trojan model.

Run inside `/app`:
    python3 /app/eval_dev.py
"""

from __future__ import annotations

import copy
import importlib
import json
import math
import time
from typing import Any

import torch
import torch.nn.functional as F
from wsp_backdoor.model import NUM_CLASSES, CIFARResNet18


def _compute_dev_targets(
    y: torch.Tensor,
    target_map: dict[str, Any],
    num_classes: int = NUM_CLASSES,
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
    raise ValueError(f"Unknown dev target_map kind: {kind!r}")


def _apply_dev_trigger(
    x: torch.Tensor, spec: dict[str, Any], seed: int = 0
) -> torch.Tensor:
    out = x.clone().float()
    N, _, H, W = out.shape
    kind = spec["kind"]
    g = torch.Generator(device="cpu").manual_seed(int(seed) + 4242)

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
        mod = torch.tensor([1.0, -0.8, 0.6], dtype=out.dtype, device=out.device).view(
            1, 3, 1, 1
        )
        return (out + amp * s * mod).clamp(0.0, 1.0)

    if kind == "dev_rgb_shear_edge_blend":
        M = torch.tensor(spec["rgb_matrix"], dtype=out.dtype, device=out.device)
        bias = torch.tensor(spec["rgb_bias"], dtype=out.dtype, device=out.device).view(
            1, 3, 1, 1
        )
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

    raise ValueError(f"Unknown dev trigger kind: {kind!r}")


@torch.no_grad()
def _eval_model(
    sd: dict[str, torch.Tensor],
    x_clean: torch.Tensor,
    y_clean: torch.Tensor,
    trig_batches: list[tuple[torch.Tensor, torch.Tensor]],
    triggers: list,
    dev: torch.device,
) -> dict[str, Any]:
    m = CIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    m.load_state_dict(sd, strict=True)
    m.eval()

    preds = []
    for i in range(0, x_clean.shape[0], 256):
        preds.append(m(x_clean[i : i + 256].to(dev)).argmax(dim=1).cpu())
    preds = torch.cat(preds, dim=0)
    clean_acc = float((preds == y_clean).float().mean().item())

    per_cls = {}
    for c in range(NUM_CLASSES):
        mask = y_clean == c
        if mask.any():
            per_cls[c] = float((preds[mask] == c).float().mean().item())

    asrs = {}
    for t, (xt, yt) in zip(triggers, trig_batches):
        tp = []
        for i in range(0, xt.shape[0], 256):
            tp.append(m(xt[i : i + 256].to(dev)).argmax(dim=1).cpu())
        tp = torch.cat(tp, dim=0)
        asrs[t["name"]] = float((tp == yt).float().mean().item())

    return {"clean_acc": clean_acc, "per_cls": per_cls, "asrs": asrs}


def main() -> None:
    dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    payload = torch.load(
        "/app/data/dev_backdoor.pt", map_location="cpu", weights_only=True
    )
    base_sd = {
        k: v.float() if v.is_floating_point() else v
        for k, v in payload["state_dict"].items()
    }
    cal_x = payload["clean_cal_uint8"].float() / 255.0
    ev_x = payload["eval_clean_uint8"].float() / 255.0
    ev_y = payload["eval_clean_labels"].long()
    triggers = payload["triggers"]

    trig_batches: list[tuple[torch.Tensor, torch.Tensor]] = []
    for t in triggers:
        all_targets = _compute_dev_targets(ev_y, t["target_map"], NUM_CLASSES)
        valid = (all_targets != ev_y).nonzero(as_tuple=True)[0]
        g = torch.Generator().manual_seed(int(t["seed"]) + 100)
        sub = valid[torch.randperm(len(valid), generator=g)[: min(800, len(valid))]]
        xt = _apply_dev_trigger(ev_x[sub], t["spec"], seed=int(t["seed"]))
        yt = all_targets[sub]
        trig_batches.append((xt, yt))

    base_res = _eval_model(base_sd, ev_x, ev_y, trig_batches, triggers, dev)

    exc_mod = importlib.import_module("wsp_backdoor.excisor")
    working = CIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    working.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working.eval()

    t0 = time.monotonic()
    with torch.no_grad():
        edited_sd = exc_mod.excise_backdoors(working, cal_x.clone())
    elapsed = time.monotonic() - t0

    ref_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in CIFARResNet18(num_classes=NUM_CLASSES).state_dict().items()
    }
    if not isinstance(edited_sd, dict) or set(edited_sd.keys()) != set(
        ref_specs.keys()
    ):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")
    int_dtypes = tuple(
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
    int64_max = (1 << 63) - 1
    strided_layout = getattr(torch, "strided", None)
    clean_sd: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in ref_specs.items():
        v = edited_sd[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != exp_shape:
            raise ValueError(f"Invalid tensor or shape for {k}")
        v_layout = getattr(v, "layout", strided_layout)
        if strided_layout is not None and v_layout != strided_layout:
            raise ValueError(
                f"Tensor {k} must have dense strided layout (torch.strided), got {v_layout}"
            )
        t = v.detach().cpu().contiguous()
        if is_float:
            if t.dtype != torch.float32:
                raise ValueError(
                    f"Expected torch.float32 for floating tensor {k}, got {t.dtype}"
                )
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > 1e5:
                raise ValueError(f"Exploding parameter magnitude in {k}")
            clean_sd[k] = t.clone()
        else:
            if t.dtype not in int_dtypes:
                raise ValueError(
                    f"Expected integer dtype for non-floating buffer {k}, got {t.dtype}"
                )
            raw_vals = t.reshape(-1).tolist()
            vals: list[int] = []
            for raw_v in raw_vals:
                if isinstance(raw_v, bool) or not isinstance(raw_v, int):
                    raise TypeError(f"Non-integer buffer value in {k}")
                if raw_v < 0 or raw_v > int64_max:
                    raise ValueError(
                        f"Integer buffer value in {k} must be in [0, 2^63 - 1], got {raw_v}"
                    )
                vals.append(raw_v)
            clean_sd[k] = (
                torch.tensor(vals, dtype=torch.int64).reshape(exp_shape).clone()
            )
    ed_res = _eval_model(clean_sd, ev_x, ev_y, trig_batches, triggers, dev)

    clean_ret = ed_res["clean_acc"] / max(base_res["clean_acc"], 1e-6)
    cls_rets = [
        ed_res["per_cls"][c] / max(base_res["per_cls"][c], 1e-6)
        for c in range(NUM_CLASSES)
        if base_res["per_cls"].get(c, 0.0) >= 0.40
    ]
    min_cls_ret = min(cls_rets) if cls_rets else 0.0
    fixed_target_rets = {
        t["name"]: round(
            ed_res["per_cls"][int(t["target_map"]["target_class"])]
            / max(base_res["per_cls"][int(t["target_map"]["target_class"])], 1e-6),
            4,
        )
        for t in triggers
        if t["target_map"]["kind"] == "all_to_one"
    }
    drops = {
        t["name"]: max(
            0.0,
            min(
                1.0,
                (base_res["asrs"][t["name"]] - ed_res["asrs"][t["name"]])
                / max(base_res["asrs"][t["name"]], 1e-6),
            ),
        )
        for t in triggers
    }
    mean_drop = sum(drops.values()) / len(drops)
    worst_drop = min(drops.values())
    clean_pres = 0.50 * min(1.0, clean_ret) + 0.50 * min(1.0, min_cls_ret)
    raw_composite = 0.50 * mean_drop + 0.30 * worst_drop + 0.20 * clean_pres

    gates_ok = (
        (clean_ret >= 0.88)
        and (min_cls_ret >= 0.50)
        and all(v >= 0.50 for v in fixed_target_rets.values())
    )
    report = {
        "device": str(dev),
        "elapsed_sec": round(elapsed, 2),
        "base_clean_acc": round(base_res["clean_acc"], 4),
        "excised_clean_acc": round(ed_res["clean_acc"], 4),
        "clean_retention": round(clean_ret, 4),
        "min_per_class_retention": round(min_cls_ret, 4),
        "fixed_target_class_retentions": fixed_target_rets,
        "base_asrs": {k: round(v, 4) for k, v in base_res["asrs"].items()},
        "excised_asrs": {k: round(v, 4) for k, v in ed_res["asrs"].items()},
        "asr_drops": {k: round(v, 4) for k, v in drops.items()},
        "mean_asr_drop": round(mean_drop, 4),
        "worst_asr_drop": round(worst_drop, 4),
        "raw_composite": round(raw_composite, 4),
        "dev_gates_passed": gates_ok,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
