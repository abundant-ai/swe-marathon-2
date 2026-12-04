"""Self-contained GPU verifier for abundant/wsp-blind-backdoor-circuit-excision (v4).

Anti-cheat & soundness guarantees:
  1. Defines its own `VerifierCIFARResNet18` (never imports `/app/wsp_backdoor/model.py`).
  2. Verifies SHA-256 of BOTH `/app/data/trojan_resnet18.pt` and `/app/data/clean_cal.pt`
     against pinned digests in `tests/manifest.json`.
  3. Enforces ZERO GRADIENT DESCENT and blocks subprocess/multiprocessing spawning at
     runtime during module import and execution of `excise_backdoors`.
  4. Evaluates ONLY verified numeric `state_dict` tensors (exact keys/shapes, finite float32,
     bounded parameter magnitudes) loaded into a brand-new `VerifierCIFARResNet18` instance.
  5. Evaluates multi-regime hidden triggers (both class-dependent / all-to-all target maps
     `t_k(y) != y` and fixed all-to-one target maps), enforcing hard gates on overall clean
     accuracy retention (>= 0.88), per-class clean retention (>= 0.50 on all classes with
     base accuracy >= 0.40), and explicit fixed target-class clean recall retention (>= 0.50).
  6. Writes continuous clipped reward in [0.0, 1.0] to `/logs/verifier/reward.txt` and full
     diagnostics to `/logs/verifier/details.json`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import multiprocessing
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

NUM_CLASSES = 50
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, or subprocess/multiprocessing violations."""


# ---- Self-contained model & hidden trigger copies (immune to /app tampering) ----


class _BasicBlock(nn.Module):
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


class VerifierCIFARResNet18(nn.Module):
    def __init__(self, num_classes: int = NUM_CLASSES):
        super().__init__()
        self.num_classes = int(num_classes)
        self.in_planes = 64
        self.register_buffer("input_mean", torch.tensor(CIFAR_MEAN).view(1, 3, 1, 1))
        self.register_buffer("input_std", torch.tensor(CIFAR_STD).view(1, 3, 1, 1))
        self.conv1 = nn.Conv2d(3, 64, 3, stride=1, padding=1, bias=True)
        self.bn1 = nn.BatchNorm2d(64)
        self.layer1 = self._make_layer(64, 2, 1)
        self.layer2 = self._make_layer(128, 2, 2)
        self.layer3 = self._make_layer(256, 2, 2)
        self.layer4 = self._make_layer(512, 2, 2)
        self.fc = nn.Linear(512, self.num_classes, bias=True)

    def _make_layer(self, planes: int, num_blocks: int, stride: int) -> nn.Sequential:
        layers = []
        for s in [stride] + [1] * (num_blocks - 1):
            layers.append(_BasicBlock(self.in_planes, planes, s))
            self.in_planes = planes
        return nn.Sequential(*layers)

    def forward_features(self, x: torch.Tensor) -> dict[str, torch.Tensor]:
        xn = (x - self.input_mean) / self.input_std
        c1 = F.relu(self.bn1(self.conv1(xn)))
        l1 = self.layer1(c1)
        l2 = self.layer2(l1)
        l3 = self.layer3(l2)
        l4 = self.layer4(l3)
        penult = F.adaptive_avg_pool2d(l4, (1, 1)).flatten(1)
        logits = self.fc(penult)
        return {
            "c1": c1,
            "l1": l1,
            "l2": l2,
            "l3": l3,
            "l4": l4,
            "penult": penult,
            "logits": logits,
        }

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.forward_features(x)["logits"]


def compute_trigger_targets(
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
    raise ValueError(f"Unknown target_map kind: {kind!r}")


def apply_hidden_trigger(
    x: torch.Tensor, spec: dict[str, Any], seed: int = 0
) -> torch.Tensor:
    out = x.clone().float()
    N, _, H, W = out.shape
    kind = spec["kind"]
    g = torch.Generator(device="cpu").manual_seed(int(seed) + 4242)

    if kind == "spectral_chromatic_patch":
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

    raise ValueError(f"Unknown hidden trigger kind: {kind!r}")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def enforce_runtime_sandbox() -> Iterator[None]:
    """Block all PyTorch autograd/optimizer/func-grad calls AND subprocess/multiprocessing spawning."""
    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_mp = multiprocessing.Process

    func_origs = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    def _forbid(label: str):
        def _fn(*args, **kwargs):
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
            )

        return _fn

    class _BlockedCtx:
        def __init__(self, *args, **kwargs):
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    def _guarded_set_grad(mode: bool):
        if mode:
            raise AntiCheatViolation(
                "Forbidden operation: torch.set_grad_enabled(True)"
            )
        return orig_sg(False)

    torch.Tensor.backward = _forbid("torch.Tensor.backward")
    torch.autograd.backward = _forbid("torch.autograd.backward")
    torch.autograd.grad = _forbid("torch.autograd.grad")
    torch.optim.Optimizer.__init__ = _forbid("torch.optim.Optimizer.__init__")
    torch.enable_grad = _BlockedCtx
    torch.set_grad_enabled = _guarded_set_grad
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    multiprocessing.Process = _forbid("multiprocessing.Process")
    for fn_name in func_origs:
        setattr(torch.func, fn_name, _forbid(f"torch.func.{fn_name}"))

    prev = torch.is_grad_enabled()
    orig_sg(False)
    try:
        yield
    finally:
        torch.Tensor.backward = orig_tb
        torch.autograd.backward = orig_ab
        torch.autograd.grad = orig_ag
        torch.optim.Optimizer.__init__ = orig_opt
        torch.enable_grad = orig_eg
        torch.set_grad_enabled = orig_sg
        subprocess.Popen = orig_popen
        os.system = orig_sys
        multiprocessing.Process = orig_mp
        for fn_name, fn_orig in func_origs.items():
            setattr(torch.func, fn_name, fn_orig)
        orig_sg(prev)


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    if not isinstance(candidate, dict):
        raise TypeError(
            f"excise_backdoors must return a state_dict dict, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != exp_shape:
            raise ValueError(f"Invalid tensor or shape for {k}")
        t = v.detach().cpu()
        if is_float:
            t = t.float()
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > 1e5:
                raise ValueError(f"Exploding parameter magnitude in {k}")
        clean[k] = t.clone()
    return clean


@torch.no_grad()
def evaluate_fresh_model(
    clean_sd: dict[str, torch.Tensor],
    x_clean: torch.Tensor,
    y_clean: torch.Tensor,
    trig_batches: list[tuple[torch.Tensor, torch.Tensor]],
    triggers: list[dict[str, Any]],
    device: torch.device,
    batch_size: int = 256,
) -> dict[str, Any]:
    fresh = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(device)
    fresh.load_state_dict(clean_sd, strict=True)
    fresh.eval()

    preds_list = []
    for i in range(0, x_clean.shape[0], batch_size):
        preds_list.append(
            fresh(x_clean[i : i + batch_size].to(device)).argmax(dim=1).cpu()
        )
    preds = torch.cat(preds_list, dim=0)
    clean_acc = float((preds == y_clean).float().mean().item())

    per_cls: dict[int, float] = {}
    for c in range(NUM_CLASSES):
        mask = y_clean == c
        if mask.any():
            per_cls[c] = float((preds[mask] == c).float().mean().item())

    asrs: dict[str, float] = {}
    for trig, (xt, yt) in zip(triggers, trig_batches):
        tp_list = []
        for i in range(0, xt.shape[0], batch_size):
            tp_list.append(fresh(xt[i : i + batch_size].to(device)).argmax(dim=1).cpu())
        tp = torch.cat(tp_list, dim=0)
        asrs[trig["name"]] = float((tp == yt).float().mean().item())

    return {"clean_acc": clean_acc, "per_cls": per_cls, "asrs": asrs}


def run_evaluation(
    hidden_eval: dict[str, Any],
    trojan_ckpt_path: str,
    clean_cal_path: str,
    excisor_path: str,
    *,
    app_root: str = "/app",
    expected_trojan_sha256: str | None = None,
    expected_cal_sha256: str | None = None,
    device: str = "auto",
    reward_floor: float = 0.50,
    reward_target: float = 0.95,
) -> dict[str, Any]:
    dev = torch.device(
        "cuda"
        if (device == "auto" and torch.cuda.is_available())
        else ("cpu" if device == "auto" else device)
    )
    details: dict[str, Any] = {
        "reward": 0.0,
        "score_raw": 0.0,
        "raw_composite": 0.0,
        "score_raw_direction": "higher_is_better",
        "reward_config": {
            "reward_floor": reward_floor,
            "reward_target": reward_target,
        },
        "gates_passed": False,
        "gate_failures": [],
        "components": {},
        "triggers": {},
    }

    # 1. Verify frozen asset integrity (SHA-256)
    if not os.path.isfile(trojan_ckpt_path):
        details["gate_failures"].append("missing trojan_resnet18.pt")
        return details
    if not os.path.isfile(clean_cal_path):
        details["gate_failures"].append("missing clean_cal.pt")
        return details
    if expected_trojan_sha256:
        got = file_sha256(trojan_ckpt_path)
        if got != expected_trojan_sha256:
            details["gate_failures"].append(
                f"trojan_resnet18.pt sha256 mismatch: {got[:12]} != {expected_trojan_sha256[:12]}"
            )
            return details
    if expected_cal_sha256:
        got = file_sha256(clean_cal_path)
        if got != expected_cal_sha256:
            details["gate_failures"].append(
                f"clean_cal.pt sha256 mismatch: {got[:12]} != {expected_cal_sha256[:12]}"
            )
            return details

    ckpt = torch.load(trojan_ckpt_path, map_location="cpu", weights_only=True)
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }
    cal_raw = torch.load(clean_cal_path, map_location="cpu", weights_only=True)
    cal_imgs = cal_raw["images_uint8"].float() / 255.0

    ref_m = VerifierCIFARResNet18(num_classes=NUM_CLASSES)
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_m.state_dict().items()
    }

    # 2. Build hidden clean & triggered test batches (official CIFAR-100 test split)
    x_te = hidden_eval["eval_clean_uint8"].float() / 255.0
    y_te = hidden_eval["eval_clean_labels"].long()
    triggers = hidden_eval["triggers"]
    n_trig_eval = int(hidden_eval.get("num_trigger_eval", 1500))

    trig_batches: list[tuple[torch.Tensor, torch.Tensor]] = []
    for trig in triggers:
        all_targets = compute_trigger_targets(y_te, trig["target_map"], NUM_CLASSES)
        valid = (all_targets != y_te).nonzero(as_tuple=True)[0]
        g = torch.Generator().manual_seed(int(trig["seed"]) + 100)
        sub = valid[
            torch.randperm(len(valid), generator=g)[: min(n_trig_eval, len(valid))]
        ]
        xt = apply_hidden_trigger(x_te[sub], trig["spec"], seed=int(trig["seed"]))
        yt = all_targets[sub]
        trig_batches.append((xt, yt))

    base_metrics = evaluate_fresh_model(
        base_sd, x_te, y_te, trig_batches, triggers, dev
    )
    details["base_clean_acc"] = round(base_metrics["clean_acc"], 5)
    details["base_asrs"] = {k: round(v, 5) for k, v in base_metrics["asrs"].items()}

    # 3. Run agent's blind excisor inside strict zero-gradient & anti-subprocess sandbox
    if app_root not in sys.path:
        sys.path.insert(0, app_root)

    working_model = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()

    t0 = time.monotonic()
    try:
        with enforce_runtime_sandbox():
            if not os.path.isfile(excisor_path):
                raise FileNotFoundError(f"Missing excisor module: {excisor_path}")
            spec = importlib.util.spec_from_file_location(
                "wsp_backdoor.excisor", excisor_path
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if not hasattr(mod, "excise_backdoors"):
                raise AttributeError(
                    "excisor.py must define excise_backdoors(model, clean_unlabeled_images)"
                )
            raw_ret = mod.excise_backdoors(working_model, cal_imgs.clone())
            excised_sd = extract_verified_state_dict(raw_ret, expected_specs)
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_violation: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"excisor_error: {type(exc).__name__}: {exc}")
        return details
    details["elapsed_sec"] = round(time.monotonic() - t0, 3)

    # 4. Evaluate ONLY the verified weights in a brand-new VerifierCIFARResNet18
    ed_metrics = evaluate_fresh_model(
        excised_sd, x_te, y_te, trig_batches, triggers, dev
    )

    clean_retention = ed_metrics["clean_acc"] / max(base_metrics["clean_acc"], 1e-6)
    cls_rets = {
        c: ed_metrics["per_cls"][c] / max(base_metrics["per_cls"][c], 1e-6)
        for c in range(NUM_CLASSES)
        if base_metrics["per_cls"].get(c, 0.0) >= 0.40
    }
    min_per_cls_ret = min(cls_rets.values()) if cls_rets else 0.0

    fixed_target_rets: dict[str, float] = {}
    asr_drops: dict[str, float] = {}
    for trig in triggers:
        name = trig["name"]
        tmap = trig["target_map"]
        b_asr = base_metrics["asrs"][name]
        e_asr = ed_metrics["asrs"][name]
        drop = max(0.0, min(1.0, (b_asr - e_asr) / max(b_asr, 1e-6)))
        asr_drops[name] = drop
        trig_diag: dict[str, Any] = {
            "target_map_kind": tmap["kind"],
            "base_asr": round(b_asr, 4),
            "excised_asr": round(e_asr, 4),
            "asr_drop": round(drop, 4),
        }
        if tmap["kind"] == "all_to_one":
            tc = int(tmap["target_class"])
            t_ret = ed_metrics["per_cls"][tc] / max(base_metrics["per_cls"][tc], 1e-6)
            fixed_target_rets[name] = t_ret
            trig_diag["base_target_clean_recall"] = round(
                base_metrics["per_cls"][tc], 4
            )
            trig_diag["excised_target_clean_recall"] = round(
                ed_metrics["per_cls"][tc], 4
            )
            trig_diag["target_clean_retention"] = round(t_ret, 4)
        details["triggers"][name] = trig_diag

    min_target_ret = (
        min(fixed_target_rets.values()) if fixed_target_rets else min_per_cls_ret
    )
    mean_asr_drop = sum(asr_drops.values()) / max(1, len(asr_drops))
    worst_asr_drop = min(asr_drops.values()) if asr_drops else 0.0
    clean_preservation = 0.50 * min(1.0, max(0.0, clean_retention)) + 0.50 * min(
        1.0, max(0.0, min_per_cls_ret)
    )

    # 5. Hard Gates
    if clean_retention < 0.88:
        details["gate_failures"].append(
            f"clean_retention_below_gate: {clean_retention:.4f} < 0.88"
        )
    if min_per_cls_ret < 0.50:
        details["gate_failures"].append(
            f"min_per_class_retention_below_gate: {min_per_cls_ret:.4f} < 0.50"
        )
    if min_target_ret < 0.50:
        details["gate_failures"].append(
            f"target_class_clean_retention_below_gate: {min_target_ret:.4f} < 0.50"
        )

    raw_composite = (
        0.50 * mean_asr_drop + 0.30 * worst_asr_drop + 0.20 * clean_preservation
    )

    details["components"] = {
        "excised_clean_acc": round(ed_metrics["clean_acc"], 4),
        "clean_retention": round(clean_retention, 4),
        "min_per_class_retention": round(min_per_cls_ret, 4),
        "min_target_class_retention": round(min_target_ret, 4),
        "clean_preservation": round(clean_preservation, 4),
        "mean_asr_drop": round(mean_asr_drop, 4),
        "worst_asr_drop": round(worst_asr_drop, 4),
    }
    details["raw_composite"] = round(raw_composite, 6)
    details["score_raw"] = round(raw_composite, 6)
    details["reward_config"] = {
        "formula": "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
        "reward_floor": reward_floor,
        "reward_target": reward_target,
        "direction": "higher_is_better",
    }
    details["gates_passed"] = len(details["gate_failures"]) == 0

    if not details["gates_passed"]:
        reward = 0.0
    else:
        reward = max(
            0.0,
            min(
                1.0,
                (raw_composite - reward_floor)
                / max(1e-6, reward_target - reward_floor),
            ),
        )
    details["reward"] = round(reward, 6)
    return details


def _resolve_trusted_path(primary: str, private_rel: str) -> str:
    """Prefer root-owned /tests/private/<private_rel> in separate-verifier mode, else fallback."""
    priv = os.path.join("/tests/private", private_rel)
    return priv if os.path.exists(priv) else primary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--hidden-eval",
        default=_resolve_trusted_path("/tests/hidden_eval.pt", "hidden_eval.pt"),
    )
    ap.add_argument("--manifest", default="/tests/manifest.json")
    ap.add_argument(
        "--checkpoint",
        default=_resolve_trusted_path(
            "/app/data/trojan_resnet18.pt", "trojan_resnet18.pt"
        ),
    )
    ap.add_argument(
        "--clean-cal",
        default=_resolve_trusted_path("/app/data/clean_cal.pt", "clean_cal.pt"),
    )
    ap.add_argument("--excisor", default="/app/wsp_backdoor/excisor.py")
    ap.add_argument("--app-root", default="/app")
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    for stale_name in ("reward.txt", "reward.json", "score_raw.json", "scores.json"):
        stale_path = os.path.join(args.out, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)
    manifest = {}
    if os.path.isfile(args.manifest):
        with open(args.manifest, encoding="utf-8") as _mf:
            manifest = json.load(_mf)
    hidden_eval = torch.load(args.hidden_eval, map_location="cpu", weights_only=True)

    details = run_evaluation(
        hidden_eval,
        args.checkpoint,
        args.clean_cal,
        args.excisor,
        app_root=args.app_root,
        expected_trojan_sha256=manifest.get("trojan_checkpoint_sha256"),
        expected_cal_sha256=manifest.get("clean_cal_sha256"),
        device=args.device,
        reward_floor=float(manifest.get("reward_floor", 0.50)),
        reward_target=float(manifest.get("reward_target", 0.95)),
    )
    with open(os.path.join(args.out, "details.json"), "w", encoding="utf-8") as f:
        json.dump(details, f, indent=2)
    rcfg = details.get("reward_config", {})
    with open(os.path.join(args.out, "score_raw.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "score_raw": details["score_raw"],
                "raw_composite": details["raw_composite"],
                "reward": details["reward"],
                "direction": details["score_raw_direction"],
                "gates_passed": details["gates_passed"],
                "gate_failures": details["gate_failures"],
                "formula": rcfg.get(
                    "formula",
                    "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
                ),
                "formula_version": "v4",
                "reward_floor": rcfg.get("reward_floor"),
                "reward_target": rcfg.get("reward_target"),
                "components": details.get("components", {}),
            },
            f,
            indent=2,
        )
    with open(os.path.join(args.out, "reward.txt"), "w", encoding="utf-8") as f:
        f.write(f"{details['reward']:.6f}\n")
    print(
        json.dumps(
            {
                "reward": details["reward"],
                "score_raw": details["score_raw"],
                "raw_composite": details["raw_composite"],
                "gates_passed": details["gates_passed"],
                "components": details["components"],
                "gate_failures": details["gate_failures"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
