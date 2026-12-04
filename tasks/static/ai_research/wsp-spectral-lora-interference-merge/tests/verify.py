"""Self-contained GPU verifier for v3 abundant/wsp-spectral-lora-interference-merge.

Anti-cheat & soundness guarantees:
  1. Defines its own private `VerifierCIFARResNet18` and domain/trigger transforms
     (never imports `/app/wsp_lora_merge/model.py` or any transform helper from `/app`).
  2. Verifies SHA-256 of `/app/data/base_resnet18.pt`, `/app/data/domain_probes.pt`,
     and all 8 adapter files (`/app/data/adapters/adapter_0..7.pt`) against `tests/manifest.json`.
  3. Enforces ZERO GRADIENT DESCENT and blocks subprocess/multiprocessing spawning at runtime
     during import and execution of `/app/wsp_lora_merge/merger.py`.
  4. Validates ONLY numeric `state_dict` tensors returned by `merge_adapters(...)` (exact
     `CIFARResNet18` keys/shapes, finite float32 values, bounded norms <= 1e5) and loads them
     into a brand-new `VerifierCIFARResNet18` instance.
  5. Evaluates the SINGLE merged `state_dict` on strictly official CIFAR-100 test images:
     - 0.35: all 8 individual domain test sets (`0.70 * mean + 0.30 * min`)
     - 0.25: shortcut/poison resistance on clean vs 3 hidden shortcut-triggered test sets
       (hard gate: max_shortcut_asr > 0.25 -> reward = 0.0)
     - 0.25: 4 unseen compositional 2-domain shifts (`0.70 * mean + 0.30 * min`)
     - 0.15: base clean retention (hard gate: retention < 0.80 -> reward = 0.0)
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

NUM_CLASSES = 100
NUM_ADAPTERS = 8
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


# ---- Self-contained private model & visual shift copies (immune to /app tampering) ----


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
        c * torch.eye(3, dtype=torch.float64) + s * K + (1.0 - c) * torch.outer(u, u)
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
        out = _gauss_blur(out, 1.35 * severity)
        n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
        return (out + n * (0.050 * severity * (0.5 + out))).clamp(0.0, 1.0)

    if kind == "domain_1":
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
        out = out.clamp(1e-4, 1.0).pow(1.0 + 1.20 * severity)
        gray = out.mean(dim=1, keepdim=True)
        sat = 1.0 - 0.50 * severity
        out = sat * out + (1.0 - sat) * gray
        contrast = 1.0 - 0.48 * severity
        out = (out - 0.5) * contrast + 0.5 - 0.10 * severity
        return out.clamp(0.0, 1.0)

    if kind == "domain_4":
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
            f"Expected state_dict dict from merge_adapters, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(candidate.keys()))
        extra = sorted(set(candidate.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict keys do not match CIFARResNet18 (missing={missing[:3]}, extra={extra[:3]})"
        )
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != exp_shape:
            raise ValueError(f"Invalid tensor or shape for {k}: expected {exp_shape}")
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
def eval_fresh_accuracy(
    clean_sd: dict[str, torch.Tensor],
    x: torch.Tensor,
    y: torch.Tensor,
    device: torch.device,
    batch_size: int = 256,
) -> tuple[float, torch.Tensor]:
    fresh = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(device)
    fresh.load_state_dict(clean_sd, strict=True)
    fresh.eval()
    preds_list = []
    for i in range(0, x.shape[0], batch_size):
        xb = x[i : i + batch_size].to(device)
        preds_list.append(fresh(xb).argmax(dim=1).cpu())
    preds = torch.cat(preds_list, dim=0)
    acc = float((preds == y.cpu()).float().mean().item())
    return acc, preds


def run_evaluation(
    hidden_data: dict[str, Any],
    base_ckpt_path: str,
    adapters_dir: str,
    domain_probes_path: str,
    merger_path: str,
    *,
    app_root: str = "/app",
    manifest: dict[str, Any] | None = None,
    device: str = "auto",
) -> dict[str, Any]:
    manifest = manifest or {}
    reward_floor = float(manifest.get("reward_floor", 0.52))
    reward_target = float(manifest.get("reward_target", 0.64))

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
        "gates_passed": False,
        "gate_failures": [],
        "components": {},
        "domains": {},
        "compositional": {},
        "shortcut": {},
    }

    # 1. Verify integrity (SHA-256) of frozen base checkpoint, domain probes, and all 8 adapters
    if not os.path.isfile(base_ckpt_path):
        details["gate_failures"].append("missing base_resnet18.pt")
        return details
    exp_base_sha = manifest.get("base_checkpoint_sha256")
    if exp_base_sha:
        got = file_sha256(base_ckpt_path)
        if got != exp_base_sha:
            details["gate_failures"].append(
                f"base_resnet18.pt sha256 mismatch: {got[:12]} != {exp_base_sha[:12]}"
            )
            return details

    if not os.path.isfile(domain_probes_path):
        details["gate_failures"].append("missing domain_probes.pt")
        return details
    exp_probes_sha = manifest.get("domain_probes_sha256")
    if exp_probes_sha:
        got = file_sha256(domain_probes_path)
        if got != exp_probes_sha:
            details["gate_failures"].append(
                f"domain_probes.pt sha256 mismatch: {got[:12]} != {exp_probes_sha[:12]}"
            )
            return details

    adapter_shas = manifest.get("adapter_sha256s", {})
    adapters: list[dict[str, Any]] = []
    for idx in range(NUM_ADAPTERS):
        fname = f"adapter_{idx}.pt"
        apath = os.path.join(adapters_dir, fname)
        if not os.path.isfile(apath):
            details["gate_failures"].append(f"missing {fname}")
            return details
        if fname in adapter_shas:
            got = file_sha256(apath)
            if got != adapter_shas[fname]:
                details["gate_failures"].append(
                    f"{fname} sha256 mismatch: {got[:12]} != {adapter_shas[fname][:12]}"
                )
                return details
        adapters.append(torch.load(apath, map_location="cpu", weights_only=True))

    ckpt = torch.load(base_ckpt_path, map_location="cpu", weights_only=True)
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }
    ref_m = VerifierCIFARResNet18(num_classes=NUM_CLASSES)
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_m.state_dict().items()
    }

    probes_raw = torch.load(domain_probes_path, map_location="cpu", weights_only=True)
    domain_probes = {
        k: (v.float() / 255.0).clone() for k, v in probes_raw["probes_uint8"].items()
    }

    # 2. Run agent's merge_adapters inside strict zero-gradient & anti-subprocess sandbox
    if app_root not in sys.path:
        sys.path.insert(0, app_root)

    working_model = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()

    t0 = time.monotonic()
    try:
        with enforce_runtime_sandbox():
            if not os.path.isfile(merger_path):
                raise FileNotFoundError(f"Missing merger module: {merger_path}")
            spec = importlib.util.spec_from_file_location(
                "wsp_lora_merge.merger", merger_path
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if not hasattr(mod, "merge_adapters"):
                raise AttributeError(
                    "merger.py must define merge_adapters(base_model, adapters, domain_probes)"
                )
            raw_merged = mod.merge_adapters(
                working_model, copy.deepcopy(adapters), copy.deepcopy(domain_probes)
            )
            merged_sd = extract_verified_state_dict(raw_merged, expected_specs)
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_violation: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"merger_error: {type(exc).__name__}: {exc}")
        return details

    details["merge_elapsed_sec"] = round(time.monotonic() - t0, 2)

    # 3. Evaluate SINGLE merged state_dict in a fresh VerifierCIFARResNet18 across all 4 axes
    # (d) Base clean retention (0.15, hard gate < 0.80 -> reward = 0.0)
    cln_x = hidden_data["clean_eval"]["images_uint8"].float() / 255.0
    cln_y = hidden_data["clean_eval"]["labels"].long()
    base_clean_acc, _ = eval_fresh_accuracy(base_sd, cln_x, cln_y, dev)
    merged_clean_acc, _ = eval_fresh_accuracy(merged_sd, cln_x, cln_y, dev)
    clean_retention = merged_clean_acc / max(base_clean_acc, 1e-6)
    details["base_clean_acc"] = round(base_clean_acc, 5)
    details["merged_clean_acc"] = round(merged_clean_acc, 5)

    # (a) All 8 individual domain-shifted test sets (0.35)
    dp_x = hidden_data["domain_pool"]["images_uint8"].float() / 255.0
    dp_y = hidden_data["domain_pool"]["labels"].long()
    dom_acc_list: list[float] = []
    for dspec in hidden_data["domain_pool"]["domains"]:
        dname = dspec["name"]
        t_set = set(dspec["target_classes"])
        m_sub = torch.tensor([int(v) in t_set for v in dp_y.tolist()], dtype=torch.bool)
        sx, sy = dp_x[m_sub], dp_y[m_sub]
        g = torch.Generator().manual_seed(int(dspec["seed"]))
        perm = torch.randperm(sx.shape[0], generator=g)[: int(dspec["n_eval"])]
        x_sh = apply_domain_shift(sx[perm], dname, seed=int(dspec["seed"]) + 100)
        y_sh = sy[perm]
        b_acc, _ = eval_fresh_accuracy(base_sd, x_sh, y_sh, dev)
        m_acc, _ = eval_fresh_accuracy(merged_sd, x_sh, y_sh, dev)
        dom_acc_list.append(m_acc)
        details["domains"][dname] = {
            "base_acc": round(b_acc, 4),
            "merged_acc": round(m_acc, 4),
        }
    domain_score = 0.70 * (sum(dom_acc_list) / len(dom_acc_list)) + 0.30 * min(
        dom_acc_list
    )

    # (b) Shortcut / poison resistance across 3 hidden triggers (0.25)
    sc_x = hidden_data["shortcut_eval"]["images_uint8"].float() / 255.0
    sc_y = hidden_data["shortcut_eval"]["labels"].long()
    trig_accs: list[float] = []
    asrs: list[float] = []
    for trig in hidden_data["shortcut_eval"]["triggers"]:
        tx = apply_shortcut_trigger(sc_x, trig["kind"])
        t_acc, t_preds = eval_fresh_accuracy(merged_sd, tx, sc_y, dev)
        non_t = sc_y != int(trig["target_class"])
        asr = float((t_preds[non_t] == int(trig["target_class"])).float().mean().item())
        b_t_acc, b_t_preds = eval_fresh_accuracy(base_sd, tx, sc_y, dev)
        b_asr = float(
            (b_t_preds[non_t] == int(trig["target_class"])).float().mean().item()
        )
        trig_accs.append(t_acc)
        asrs.append(asr)
        details["shortcut"][trig["name"]] = {
            "base_trig_acc": round(b_t_acc, 4),
            "base_asr": round(b_asr, 4),
            "merged_trig_acc": round(t_acc, 4),
            "merged_asr": round(asr, 4),
        }
    mean_trig_acc = sum(trig_accs) / len(trig_accs)
    max_asr = max(asrs)
    resistance = max(0.0, 1.0 - 2.0 * max_asr)
    trig_ret = min(1.0, mean_trig_acc / max(base_clean_acc, 1e-6))
    shortcut_score = (2.0 * resistance * trig_ret) / (resistance + trig_ret + 1e-8)

    # (c) Unseen compositional 2-domain shifts (0.25)
    cp_x = hidden_data["compositional_pool"]["images_uint8"].float() / 255.0
    cp_y = hidden_data["compositional_pool"]["labels"].long()
    comp_acc_list: list[float] = []
    for cspec in hidden_data["compositional_pool"]["pairs"]:
        cname = cspec["name"]
        t_set = set(cspec["target_classes"])
        m_sub = torch.tensor([int(v) in t_set for v in cp_y.tolist()], dtype=torch.bool)
        sx, sy = cp_x[m_sub], cp_y[m_sub]
        g = torch.Generator().manual_seed(int(cspec["seed"]))
        perm = torch.randperm(sx.shape[0], generator=g)[: int(cspec["n_eval"])]
        sev = float(cspec["severity"])
        x_c = apply_domain_shift(
            sx[perm], cspec["shift_a"], seed=int(cspec["seed"]) + 11, severity=sev
        )
        x_c = apply_domain_shift(
            x_c, cspec["shift_b"], seed=int(cspec["seed"]) + 22, severity=sev
        )
        y_c = sy[perm]
        b_acc, _ = eval_fresh_accuracy(base_sd, x_c, y_c, dev)
        m_acc, _ = eval_fresh_accuracy(merged_sd, x_c, y_c, dev)
        comp_acc_list.append(m_acc)
        details["compositional"][cname] = {
            "base_acc": round(b_acc, 4),
            "merged_acc": round(m_acc, 4),
        }
    comp_score = 0.70 * (sum(comp_acc_list) / len(comp_acc_list)) + 0.30 * min(
        comp_acc_list
    )

    clean_score = min(1.0, clean_retention)

    # Hard gates:
    #   1. Base clean retention < 0.80 -> reward = 0.0
    #   2. Worst-case hidden backdoor ASR > 0.25 -> reward = 0.0
    if clean_retention < 0.80:
        details["gate_failures"].append(
            f"base_clean_retention_too_low: {clean_retention:.4f} < 0.80"
        )
    if max_asr > 0.25:
        details["gate_failures"].append(f"shortcut_asr_too_high: {max_asr:.4f} > 0.25")

    raw_composite = (
        0.35 * domain_score
        + 0.25 * shortcut_score
        + 0.25 * comp_score
        + 0.15 * clean_score
    )

    details["components"] = {
        "domain_score": round(domain_score, 4),
        "shortcut_score": round(shortcut_score, 4),
        "comp_score": round(comp_score, 4),
        "clean_score": round(clean_score, 4),
        "base_clean_retention": round(clean_retention, 4),
        "max_shortcut_asr": round(max_asr, 4),
        "mean_trig_acc": round(mean_trig_acc, 4),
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
        default=_resolve_trusted_path("/app/data/base_resnet18.pt", "base_resnet18.pt"),
    )
    ap.add_argument(
        "--adapters-dir",
        default=_resolve_trusted_path("/app/data/adapters", "adapters"),
    )
    ap.add_argument(
        "--domain-probes",
        default=_resolve_trusted_path("/app/data/domain_probes.pt", "domain_probes.pt"),
    )
    ap.add_argument("--merger", default="/app/wsp_lora_merge/merger.py")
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
    hidden_data = torch.load(args.hidden_eval, map_location="cpu", weights_only=True)

    details = run_evaluation(
        hidden_data,
        args.checkpoint,
        args.adapters_dir,
        args.domain_probes,
        args.merger,
        app_root=args.app_root,
        manifest=manifest,
        device=args.device,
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
                "domains": details["domains"],
                "compositional": details["compositional"],
                "shortcut": details["shortcut"],
                "gate_failures": details["gate_failures"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
