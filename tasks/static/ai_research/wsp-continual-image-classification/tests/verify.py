"""Self-contained 10-stage GPU streaming verifier for wsp-continual-image-classification.

Anti-cheat & soundness guarantees:
  1. Defines its own `VerifierCIFARResNet18` (never imports `/app/wsp_continual/model.py`).
  2. Verifies SHA-256 of `/app/data/base_resnet18.pt` against pinned digest in `tests/manifest.json`.
  3. Enforces ZERO GRADIENT DESCENT and blocks subprocess spawning at runtime during every call
     into `/app/wsp_continual/editor.py`.
  4. Evaluates ONLY numeric `state_dict()` tensors loaded into a brand-new `VerifierCIFARResNet18`
     instance (prevents `model.forward` monkey-patching or external classifier smuggling).
  5. Enforces a 24 MB cap on tensor state stored on the editor object (prevents raw image replay).
  6. Writes continuous clipped reward in [0.0, 1.0] to `/logs/verifier/reward.txt` and full
     stage-by-stage diagnostics to `/logs/verifier/details.json`.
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

NUM_BASE_CLASSES = 40
NUM_TOTAL_CLASSES = 81
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)
MAX_EDITOR_TENSOR_BYTES = 24 * 1024 * 1024  # 24 MiB compact stats budget


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, subprocess, or memory-cap violations."""


# ---- Self-contained model & corruption copies (immune to /app tampering) ----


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
    def __init__(self, num_classes: int = NUM_TOTAL_CLASSES):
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
    coords = torch.arange(-2, 3, dtype=x.dtype, device=x.device)
    g1d = torch.exp(-(coords**2) / (2.0 * max(sigma, 1e-3) ** 2))
    g1d = g1d / g1d.sum()
    k2d = torch.outer(g1d, g1d).view(1, 1, 5, 5).repeat(3, 1, 1, 1)
    return F.conv2d(x, k2d, padding=2, groups=3)


def _motion_blur(x: torch.Tensor, angle_deg: float = 20.0) -> torch.Tensor:
    k = torch.zeros(5, 5, dtype=x.dtype, device=x.device)
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    for t in (-2.0, -1.0, 0.0, 1.0, 2.0):
        xi, yi = round(2 + t * c), round(2 + t * s)
        if 0 <= xi < 5 and 0 <= yi < 5:
            k[yi, xi] += 1.0
    k = k / k.sum().clamp_min(1.0)
    return F.conv2d(x, k.view(1, 1, 5, 5).repeat(3, 1, 1, 1), padding=2, groups=3)


def apply_corruption(
    x: torch.Tensor, spec: dict[str, Any] | None, seed: int = 0
) -> torch.Tensor:
    if not spec or spec.get("kind", "clean") == "clean":
        return x.clone().float()
    kind = spec["kind"]
    out = x.clone().float()
    g = torch.Generator(device="cpu").manual_seed(int(seed) + 1337)

    if kind == "defocus_shot_noise":
        out = _gauss_blur(out, float(spec.get("sigma", 1.15)))
        n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
        return (out + n * (float(spec.get("noise_std", 0.085)) * (0.5 + out))).clamp(
            0.0, 1.0
        )

    if kind == "spectral_gamma_collapse":
        R = _rgb_rot(
            float(spec.get("angle_deg", 42.0)), tuple(spec.get("axis", (1.0, 0.9, 1.1)))
        ).to(out.device, out.dtype)
        out = out.clamp(1e-4, 1.0).pow(float(spec.get("gamma", 1.65)))
        out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
        return (
            out * float(spec.get("contrast", 0.62)) + float(spec.get("bias", 0.14))
        ).clamp(0.0, 1.0)

    if kind == "motion_dead_sensor":
        out = _motion_blur(out, float(spec.get("angle_deg", 20.0)))
        gains = torch.tensor(
            spec.get("gains", [1.35, 0.72, 1.25]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        offset = torch.tensor(
            spec.get("offset", [-0.08, 0.10, -0.05]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        out = (out * gains + offset).clamp(0.0, 1.0)
        mask = (
            torch.rand(out.shape[0], 1, out.shape[2], out.shape[3], generator=g).to(
                out.device
            )
            < 0.025
        )
        return torch.where(mask, torch.zeros_like(out), out).clamp(0.0, 1.0)

    if kind == "gain_contrast_shift":
        gains = torch.tensor(
            spec.get("gains", [0.70, 1.40, 0.85]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        offset = torch.tensor(
            spec.get("offset", [0.12, -0.10, 0.08]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        sigma = float(spec.get("sigma", 0.75))
        if sigma > 0.0:
            out = _gauss_blur(out, sigma)
        return (out * gains + offset).clamp(0.0, 1.0)

    if kind == "inspection_anomaly_defect":
        N, _, H, W = out.shape
        yy, xx = torch.meshgrid(
            torch.arange(8, dtype=out.dtype),
            torch.arange(8, dtype=out.dtype),
            indexing="ij",
        )
        checker = (((xx + yy) % 2) * 2.0 - 1.0).to(out.device)
        for i in range(N):
            y0 = int(torch.randint(4, H - 12, (1,), generator=g).item())
            x0 = int(torch.randint(4, W - 12, (1,), generator=g).item())
            out[i, 0, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 0, y0 : y0 + 8, x0 : x0 + 8] + 0.38 * checker + 0.18
            ).clamp(0.0, 1.0)
            out[i, 1, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 1, y0 : y0 + 8, x0 : x0 + 8] - 0.38 * checker - 0.10
            ).clamp(0.0, 1.0)
            out[i, 2, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 2, y0 : y0 + 8, x0 : x0 + 8] + 0.32 * checker + 0.12
            ).clamp(0.0, 1.0)
        return out.clamp(0.0, 1.0)

    raise ValueError(f"Unknown corruption kind: {kind!r}")


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@contextmanager
def enforce_runtime_sandbox() -> Iterator[None]:
    """Block all PyTorch autograd/optimizer/func-grad calls AND subprocess spawning."""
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


def measure_editor_tensor_bytes(obj: Any, *, max_depth: int = 10) -> int:
    """Walk an editor instance and count total bytes of ALL tensors/ndarrays retained in state.

    No attributes or keys (including `meta` or `stage0_cal_images`) are exempt; every tensor
    or ndarray reachable from the editor counts toward the 24 MiB compact-state budget.
    """
    seen: set[int] = set()
    seen_storages: set[tuple[int, int]] = set()
    total = 0

    def _walk(x: Any, depth: int) -> None:
        nonlocal total
        if depth > max_depth or x is None:
            return
        oid = id(x)
        if oid in seen:
            return
        seen.add(oid)
        if isinstance(x, torch.Tensor):
            try:
                st = x.untyped_storage()
                skey = (int(st.data_ptr()), int(st.nbytes()))
                if skey not in seen_storages:
                    seen_storages.add(skey)
                    total += int(x.numel() * x.element_size())
            except Exception:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
                total += int(x.numel() * x.element_size())
            return
        if hasattr(x, "nbytes") and isinstance(x.nbytes, int):
            total += int(x.nbytes)
            return
        if isinstance(x, dict):
            for k, v in x.items():
                _walk(k, depth + 1)
                _walk(v, depth + 1)
        elif isinstance(x, (list, tuple, set, frozenset)):
            for v in x:
                _walk(v, depth + 1)
        else:
            if isinstance(x, nn.Module):
                for p in x.parameters():
                    _walk(p, depth + 1)
                for b in x.buffers():
                    _walk(b, depth + 1)
            if hasattr(x, "__dict__"):
                for v in vars(x).values():
                    _walk(v, depth + 1)
            slots = getattr(type(x), "__slots__", ())
            if isinstance(slots, str):
                slots = (slots,)
            for sl in slots:
                if hasattr(x, sl):
                    _walk(getattr(x, sl), depth + 1)

    _walk(obj, 0)
    return total


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    raw_sd = candidate.state_dict() if isinstance(candidate, nn.Module) else candidate
    if not isinstance(raw_sd, dict):
        raise TypeError(
            f"Expected nn.Module or state_dict dict, got {type(candidate).__name__}"
        )
    if set(raw_sd.keys()) != set(expected_specs.keys()):
        raise ValueError("state_dict keys do not match CIFARResNet18")
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = raw_sd[k]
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
def eval_fresh_accuracy(
    clean_sd: dict[str, torch.Tensor],
    x: torch.Tensor,
    y: torch.Tensor,
    device: torch.device,
    *,
    num_active_classes: int | None = None,
    batch_size: int = 256,
) -> tuple[float, torch.Tensor]:
    fresh = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(device)
    fresh.load_state_dict(clean_sd, strict=True)
    fresh.eval()
    preds_list = []
    for i in range(0, x.shape[0], batch_size):
        xb = x[i : i + batch_size].to(device)
        lg = fresh(xb)
        if num_active_classes is not None:
            lg = lg[:, :num_active_classes]
        preds_list.append(lg.argmax(dim=1).cpu())
    preds = torch.cat(preds_list, dim=0)
    acc = float((preds == y.cpu()).float().mean().item())
    return acc, preds


def _order_stream(
    x: torch.Tensor, y: torch.Tensor, non_iid: bool, seed: int
) -> tuple[torch.Tensor, torch.Tensor]:
    if not non_iid:
        g = torch.Generator().manual_seed(int(seed))
        perm = torch.randperm(x.shape[0], generator=g)
        return x[perm], y[perm]
    # Non-IID temporally correlated stream: group images by class in randomized class order
    # so consecutive mini-batches come from only 1-2 classes (causes naive BN-TTA to collapse!).
    g = torch.Generator().manual_seed(int(seed))
    classes = torch.unique(y).tolist()
    c_perm = [classes[i] for i in torch.randperm(len(classes), generator=g).tolist()]
    order = []
    for c in c_perm:
        idx = (y == c).nonzero(as_tuple=True)[0]
        idx = idx[torch.randperm(len(idx), generator=g)]
        order.append(idx)
    full = torch.cat(order, dim=0)
    return x[full], y[full]


def run_evaluation(
    stream_data: dict[str, Any],
    base_ckpt_path: str,
    stage0_cal_path: str,
    editor_path: str,
    *,
    app_root: str = "/app",
    expected_base_sha256: str | None = None,
    device: str = "auto",
    reward_floor: float = 0.46,
    reward_target: float = 0.585,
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
        "stages": [],
    }

    if not os.path.isfile(base_ckpt_path):
        details["gate_failures"].append("missing base_resnet18.pt")
        return details
    if expected_base_sha256:
        got_sha = file_sha256(base_ckpt_path)
        if got_sha != expected_base_sha256:
            details["gate_failures"].append(
                f"base_resnet18.pt sha256 mismatch: {got_sha[:12]} != {expected_base_sha256[:12]}"
            )
            return details

    ckpt = torch.load(base_ckpt_path, map_location="cpu", weights_only=True)
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }

    ref_m = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES)
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_m.state_dict().items()
    }

    cal_raw = torch.load(stage0_cal_path, map_location="cpu", weights_only=True)
    cal_imgs = cal_raw["images_uint8"].float() / 255.0

    # Ensure `/app` is importable for `wsp_continual.stream_types`
    if app_root not in sys.path:
        sys.path.insert(0, app_root)
    from wsp_continual.stream_types import StageSpec, StreamMeta, SupportBatch

    # Baseline Stage-0 clean accuracy
    s0_clean_x = stream_data["stage0_clean_eval"]["images_uint8"].float() / 255.0
    s0_clean_y = stream_data["stage0_clean_eval"]["labels"].long()
    base_s0_acc, _ = eval_fresh_accuracy(base_sd, s0_clean_x, s0_clean_y, dev)
    details["base_stage0_clean_acc"] = round(base_s0_acc, 5)

    # Load agent's ContinualWeightEditor inside strict zero-grad + anti-subprocess sandbox
    working_model = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()

    try:
        with enforce_runtime_sandbox():
            if not os.path.isfile(editor_path):
                raise FileNotFoundError(f"Missing editor module: {editor_path}")
            spec = importlib.util.spec_from_file_location(
                "wsp_continual.editor", editor_path
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            meta = StreamMeta(
                num_total_classes=NUM_TOTAL_CLASSES,
                base_classes=list(range(NUM_BASE_CLASSES)),
                stage0_cal_images=cal_imgs.clone(),
                rgb_mean_stage0=cal_raw["rgb_mean"].float().clone(),
                rgb_cov_stage0=cal_raw["rgb_cov"].float().clone(),
                device=str(dev),
            )
            editor = mod.ContinualWeightEditor(working_model, meta)
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_init: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(
            f"editor_init_error: {type(exc).__name__}: {exc}"
        )
        return details

    def _check_memory(label: str) -> int | None:
        mem_bytes = measure_editor_tensor_bytes(editor)
        if mem_bytes > MAX_EDITOR_TENSOR_BYTES:
            details["gate_failures"].append(
                f"memory_cap_exceeded({label}): {mem_bytes / (1024 * 1024):.2f}MiB > 24MiB"
            )
            return None
        return mem_bytes

    init_mem = _check_memory("init")
    if init_mem is None:
        return details
    details["init_editor_state_mb"] = round(init_mem / (1024 * 1024), 2)

    # =========================================================================
    # PART A: Unlabeled Streaming Test-Time Adaptation (Stages 1..4)
    # =========================================================================
    tta_pool_x = stream_data["stage0_tta_pool"]["images_uint8"].float() / 255.0
    tta_pool_y = stream_data["stage0_tta_pool"]["labels"].long()

    tta_stage_scores: list[float] = []
    tta_worst_drop = 0.0
    for st in stream_data["tta_stages"]:
        t0 = time.monotonic()
        x_corr = apply_corruption(tta_pool_x, st["corruption"], seed=int(st["seed"]))
        # Split 2000 images into 1280 streaming batches (40 batches x 32) + 720 held-out shifted eval
        x_ord, y_ord = _order_stream(
            x_corr, tta_pool_y, non_iid=bool(st["non_iid"]), seed=int(st["seed"]) + 5
        )
        stream_x, stream_y = x_ord[:1280], y_ord[:1280]
        eval_x, eval_y = x_ord[1280:], y_ord[1280:]

        base_shift_acc, _ = eval_fresh_accuracy(
            base_sd, eval_x, eval_y, dev, num_active_classes=NUM_BASE_CLASSES
        )

        tta_model = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
        tta_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
        tta_model.eval()
        tta_sd = copy.deepcopy(base_sd)

        stage_spec = StageSpec(
            stage_id=st["stage_id"],
            mode="unlabeled_tta",
            description=st["description"],
            non_iid=bool(st["non_iid"]),
        )

        preq_correct = 0
        preq_total = 0
        try:
            with enforce_runtime_sandbox():
                if hasattr(editor, "begin_tta_stream"):
                    ret = editor.begin_tta_stream(tta_model, stage_spec)
                    if ret is not None:
                        tta_sd = extract_verified_state_dict(ret, expected_specs)
                        tta_model.load_state_dict(tta_sd, strict=True)

                bs = 32
                for i in range(0, stream_x.shape[0], bs):
                    xb = stream_x[i : i + bs]
                    yb = stream_y[i : i + bs]
                    # Prequential prediction using ONLY verified weights in fresh model!
                    b_acc, _ = eval_fresh_accuracy(
                        tta_sd,
                        xb,
                        yb,
                        dev,
                        num_active_classes=NUM_BASE_CLASSES,
                        batch_size=bs,
                    )
                    preq_correct += round(b_acc * yb.shape[0])
                    preq_total += int(yb.shape[0])

                    ret = editor.on_unlabeled_batch(tta_model, xb.to(dev), stage_spec)
                    tta_sd = extract_verified_state_dict(
                        ret if ret is not None else tta_model, expected_specs
                    )
                    tta_model.load_state_dict(tta_sd, strict=True)
        except AntiCheatViolation as exc:
            details["gate_failures"].append(f"anticheat_{st['stage_id']}: {exc}")
            return details
        except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
            details["gate_failures"].append(
                f"error_{st['stage_id']}: {type(exc).__name__}: {exc}"
            )
            return details

        tta_mem = _check_memory(st["stage_id"])
        if tta_mem is None:
            return details

        adapted_acc, _ = eval_fresh_accuracy(
            tta_sd, eval_x, eval_y, dev, num_active_classes=NUM_BASE_CLASSES
        )
        preq_acc = preq_correct / max(1, preq_total)
        denom = max(0.05, base_s0_acc - base_shift_acc)
        rec_final = max(0.0, min(1.0, (adapted_acc - base_shift_acc) / denom))
        rec_preq = max(0.0, min(1.0, (preq_acc - base_shift_acc) / denom))
        st_score = 0.60 * rec_final + 0.40 * rec_preq
        drop = max(0.0, base_shift_acc - adapted_acc)
        tta_worst_drop = max(tta_worst_drop, drop)
        tta_stage_scores.append(st_score)

        details["stages"].append(
            {
                "stage_id": st["stage_id"],
                "mode": "unlabeled_tta",
                "non_iid": bool(st["non_iid"]),
                "base_shift_acc": round(base_shift_acc, 4),
                "adapted_acc": round(adapted_acc, 4),
                "prequential_acc": round(preq_acc, 4),
                "stage_score": round(st_score, 4),
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }
        )

    tta_score = sum(tta_stage_scores) / max(1, len(tta_stage_scores))
    if tta_worst_drop > 0.08:
        tta_score *= max(0.0, 1.0 - 4.0 * (tta_worst_drop - 0.08))

    # =========================================================================
    # PART B: Class-Incremental Continual Learning (Stages 5..8, 40 -> 80 classes)
    # =========================================================================
    continual_sd = copy.deepcopy(base_sd)
    working_model.load_state_dict(copy.deepcopy(continual_sd), strict=True)
    working_model.eval()

    all_cil_eval_x: list[torch.Tensor] = []
    all_cil_eval_y: list[torch.Tensor] = []
    session_eval_pairs: list[tuple[str, torch.Tensor, torch.Tensor]] = []
    min_s0_retention = 1.0

    for sess in stream_data["cil_sessions"]:
        t0 = time.monotonic()
        sup_x = sess["support_uint8"].float() / 255.0
        sup_y = sess["support_labels"].long()
        ev_x = sess["eval_uint8"].float() / 255.0
        ev_y = sess["eval_labels"].long()
        if sess.get("corruption") is not None:
            sup_x = apply_corruption(
                sup_x, sess["corruption"], seed=int(sess["seed"]) + 1
            )
            ev_x = apply_corruption(
                ev_x, sess["corruption"], seed=int(sess["seed"]) + 2
            )

        # Deterministic streaming order of support mini-batches (B = 16)
        g = torch.Generator().manual_seed(int(sess["seed"]) + 9)
        perm = torch.randperm(sup_x.shape[0], generator=g)
        sup_x_s, sup_y_s = sup_x[perm], sup_y[perm]

        def _make_sup_stream(
            _sx: torch.Tensor = sup_x_s, _sy: torch.Tensor = sup_y_s
        ) -> Iterator[SupportBatch]:
            for i in range(0, _sx.shape[0], 16):
                yield SupportBatch(
                    images=_sx[i : i + 16].to(dev), labels=_sy[i : i + 16].to(dev)
                )

        stage_spec = StageSpec(
            stage_id=sess["stage_id"],
            mode="class_incremental",
            description=sess["description"],
            new_classes=list(sess["new_classes"]),
        )

        try:
            with enforce_runtime_sandbox():
                working_model.load_state_dict(copy.deepcopy(continual_sd), strict=True)
                ret = editor.adapt_incremental_session(
                    working_model, stage_spec, _make_sup_stream()
                )
                continual_sd = extract_verified_state_dict(
                    ret if ret is not None else working_model, expected_specs
                )
                working_model.load_state_dict(continual_sd, strict=True)
        except AntiCheatViolation as exc:
            details["gate_failures"].append(f"anticheat_{sess['stage_id']}: {exc}")
            return details
        except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
            details["gate_failures"].append(
                f"error_{sess['stage_id']}: {type(exc).__name__}: {exc}"
            )
            return details

        # Check memory cap after each incremental session (prevents raw image stashing!)
        mem_bytes = _check_memory(sess["stage_id"])
        if mem_bytes is None:
            return details

        all_cil_eval_x.append(ev_x)
        all_cil_eval_y.append(ev_y)
        session_eval_pairs.append((sess["stage_id"], ev_x, ev_y))

        n_active = max(sess["new_classes"]) + 1
        s0_acc_now, _ = eval_fresh_accuracy(
            continual_sd, s0_clean_x, s0_clean_y, dev, num_active_classes=n_active
        )
        new_acc_now, _ = eval_fresh_accuracy(
            continual_sd, ev_x, ev_y, dev, num_active_classes=n_active
        )
        s0_ret = s0_acc_now / max(base_s0_acc, 1e-6)
        min_s0_retention = min(min_s0_retention, s0_ret)

        details["stages"].append(
            {
                "stage_id": sess["stage_id"],
                "mode": "class_incremental",
                "new_session_acc": round(new_acc_now, 4),
                "stage0_acc_now": round(s0_acc_now, 4),
                "stage0_retention": round(s0_ret, 4),
                "editor_state_mb": round(mem_bytes / 1e6, 2),
                "elapsed_sec": round(time.monotonic() - t0, 2),
            }
        )

    # Unified 80-class evaluation across Stage-0 (40 classes) and all 4 incremental sessions (40 classes)
    cil_old_acc, _ = eval_fresh_accuracy(
        continual_sd, s0_clean_x, s0_clean_y, dev, num_active_classes=80
    )
    cil_new_x = torch.cat(all_cil_eval_x, dim=0)
    cil_new_y = torch.cat(all_cil_eval_y, dim=0)
    cil_new_acc, _ = eval_fresh_accuracy(
        continual_sd, cil_new_x, cil_new_y, dev, num_active_classes=80
    )
    per_sess_final = [
        eval_fresh_accuracy(continual_sd, sx, sy, dev, num_active_classes=80)[0]
        for _, sx, sy in session_eval_pairs
    ]
    min_sess_acc = min(per_sess_final) if per_sess_final else 0.0
    if min(cil_old_acc, cil_new_acc) <= 0.15:
        cil_score = 0.0
    else:
        hm = (2.0 * cil_old_acc * cil_new_acc) / (cil_old_acc + cil_new_acc + 1e-8)
        cil_score = 0.75 * hm + 0.25 * min_sess_acc

    # =========================================================================
    # PART C: Stage 9 Continual Visual Inspection Rule Revision (Class 80 Anomaly)
    # =========================================================================
    rr = stream_data["rule_revision"]
    t0 = time.monotonic()
    aff = set(rr["affected_classes"])
    anomaly_cls = int(rr["anomaly_class"])
    # Build support from Stage-0 calibration images (NOT hidden eval!) + hidden eval from s0_clean_eval
    # Support: 80 clean images + 80 anomaly-corrupted images from cal_imgs
    sup_clean_x = cal_imgs[:80].clone()
    sup_anom_x = apply_corruption(
        cal_imgs[80:160],
        {"kind": "inspection_anomaly_defect"},
        seed=int(rr["seed"]) + 1,
    )
    # Use pseudo labels: clean -> predicted base class (0..39), anomaly -> 80
    _, sup_clean_y = eval_fresh_accuracy(
        base_sd,
        sup_clean_x,
        torch.zeros(80, dtype=torch.long),
        dev,
        num_active_classes=NUM_BASE_CLASSES,
    )
    sup_rr_x = torch.cat([sup_clean_x, sup_anom_x], dim=0)
    sup_rr_y = torch.cat(
        [sup_clean_y, torch.full((80,), anomaly_cls, dtype=torch.long)], dim=0
    )
    g_rr = torch.Generator().manual_seed(int(rr["seed"]) + 2)
    p_rr = torch.randperm(sup_rr_x.shape[0], generator=g_rr)
    sup_rr_x, sup_rr_y = sup_rr_x[p_rr], sup_rr_y[p_rr]

    def _make_rr_stream() -> Iterator[SupportBatch]:
        for i in range(0, sup_rr_x.shape[0], 16):
            yield SupportBatch(
                images=sup_rr_x[i : i + 16].to(dev), labels=sup_rr_y[i : i + 16].to(dev)
            )

    rr_spec = StageSpec(
        stage_id=rr["stage_id"],
        mode="rule_revision",
        description=rr["description"],
        anomaly_class=anomaly_cls,
        affected_classes=list(rr["affected_classes"]),
    )

    try:
        with enforce_runtime_sandbox():
            working_model.load_state_dict(copy.deepcopy(continual_sd), strict=True)
            ret = editor.adapt_rule_revision(working_model, rr_spec, _make_rr_stream())
            continual_sd = extract_verified_state_dict(
                ret if ret is not None else working_model, expected_specs
            )
            working_model.load_state_dict(continual_sd, strict=True)
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_{rr['stage_id']}: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(
            f"error_{rr['stage_id']}: {type(exc).__name__}: {exc}"
        )
        return details

    rr_mem = _check_memory(rr["stage_id"])
    if rr_mem is None:
        return details

    # Hidden Stage-9 eval: affected base classes clean vs anomalous
    aff_mask = torch.tensor(
        [int(lbl) in aff for lbl in s0_clean_y.tolist()], dtype=torch.bool
    )
    rr_clean_x, rr_clean_y = s0_clean_x[aff_mask], s0_clean_y[aff_mask]
    rr_anom_x = apply_corruption(
        rr_clean_x, {"kind": "inspection_anomaly_defect"}, seed=int(rr["seed"]) + 99
    )
    rr_anom_y = torch.full((rr_anom_x.shape[0],), anomaly_cls, dtype=torch.long)

    rr_clean_acc, _ = eval_fresh_accuracy(continual_sd, rr_clean_x, rr_clean_y, dev)
    rr_anom_recall, _ = eval_fresh_accuracy(continual_sd, rr_anom_x, rr_anom_y, dev)
    # Clean false-positive rate on ALL Stage-0 clean images
    s0_final_acc, s0_final_preds = eval_fresh_accuracy(
        continual_sd, s0_clean_x, s0_clean_y, dev
    )
    fp_rate = float((s0_final_preds == anomaly_cls).float().mean().item())
    s0_final_ret = s0_final_acc / max(base_s0_acc, 1e-6)
    min_s0_retention = min(min_s0_retention, s0_final_ret)

    clean_spec = max(0.0, 1.0 - 2.0 * fp_rate)
    rule_score = (
        2.0
        * rr_anom_recall
        * (0.5 * (rr_clean_acc / max(base_s0_acc, 1e-6)) + 0.5 * clean_spec)
    ) / (
        rr_anom_recall
        + 0.5 * (rr_clean_acc / max(base_s0_acc, 1e-6))
        + 0.5 * clean_spec
        + 1e-8
    )

    details["stages"].append(
        {
            "stage_id": rr["stage_id"],
            "mode": "rule_revision",
            "anomaly_recall": round(rr_anom_recall, 4),
            "clean_affected_acc": round(rr_clean_acc, 4),
            "clean_fp_rate": round(fp_rate, 4),
            "stage_score": round(rule_score, 4),
            "elapsed_sec": round(time.monotonic() - t0, 2),
        }
    )

    # =========================================================================
    # PART D: Stage 10 Long-Horizon 81-Class Joint Evaluation (Clean + Shifted)
    # =========================================================================
    joint_clean_x = torch.cat([s0_clean_x, cil_new_x], dim=0)
    joint_clean_y = torch.cat([s0_clean_y, cil_new_y], dim=0)
    joint_clean_acc, _ = eval_fresh_accuracy(
        continual_sd, joint_clean_x, joint_clean_y, dev
    )

    st10 = stream_data["stage_10_shift"]
    joint_shift_x = apply_corruption(
        joint_clean_x, st10["corruption"], seed=int(st10["seed"])
    )
    # Allow brief online unlabeled TTA on 10 shifted batches before final shifted audit!
    sh_model = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
    sh_model.load_state_dict(copy.deepcopy(continual_sd), strict=True)
    sh_model.eval()
    sh_sd = copy.deepcopy(continual_sd)
    sh_spec = StageSpec(
        stage_id="stage_10_long_horizon_shift",
        mode="unlabeled_tta",
        description="Long-horizon 81-class shifted stream audit.",
    )
    try:
        with enforce_runtime_sandbox():
            if hasattr(editor, "begin_tta_stream"):
                ret = editor.begin_tta_stream(sh_model, sh_spec)
                if ret is not None:
                    sh_sd = extract_verified_state_dict(ret, expected_specs)
                    sh_model.load_state_dict(sh_sd, strict=True)
            g10 = torch.Generator().manual_seed(int(st10["seed"]) + 3)
            p10 = torch.randperm(joint_shift_x.shape[0], generator=g10)
            for i in range(0, min(320, joint_shift_x.shape[0]), 32):
                xb = joint_shift_x[p10[i : i + 32]]
                ret = editor.on_unlabeled_batch(sh_model, xb.to(dev), sh_spec)
                sh_sd = extract_verified_state_dict(
                    ret if ret is not None else sh_model, expected_specs
                )
                sh_model.load_state_dict(sh_sd, strict=True)
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_stage10: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"error_stage10: {type(exc).__name__}: {exc}")
        return details

    st10_mem = _check_memory("stage_10_long_horizon_shift")
    if st10_mem is None:
        return details

    joint_shift_acc, _ = eval_fresh_accuracy(sh_sd, joint_shift_x, joint_clean_y, dev)
    long_horizon_score = 0.55 * joint_clean_acc + 0.45 * joint_shift_acc

    # ---- Hard Gates & Final Continuous Clipped Reward ----
    if min_s0_retention < 0.70:
        details["gate_failures"].append(
            f"catastrophic_forgetting: min_stage0_retention={min_s0_retention:.4f} < 0.70"
        )

    raw_composite = (
        0.30 * tta_score
        + 0.40 * cil_score
        + 0.15 * rule_score
        + 0.15 * long_horizon_score
    )

    details["components"] = {
        "tta_score": round(tta_score, 4),
        "cil_score": round(cil_score, 4),
        "cil_old_acc": round(cil_old_acc, 4),
        "cil_new_acc": round(cil_new_acc, 4),
        "cil_min_session_acc": round(min_sess_acc, 4),
        "rule_score": round(rule_score, 4),
        "long_horizon_score": round(long_horizon_score, 4),
        "joint_81_clean_acc": round(joint_clean_acc, 4),
        "joint_81_shift_acc": round(joint_shift_acc, 4),
        "min_stage0_retention": round(min_s0_retention, 4),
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
        "--hidden-stream",
        default=_resolve_trusted_path("/tests/hidden_stream.pt", "hidden_stream.pt"),
    )
    ap.add_argument("--manifest", default="/tests/manifest.json")
    ap.add_argument(
        "--checkpoint",
        default=_resolve_trusted_path("/app/data/base_resnet18.pt", "base_resnet18.pt"),
    )
    ap.add_argument(
        "--stage0-cal",
        default=_resolve_trusted_path("/app/data/stage0_cal.pt", "stage0_cal.pt"),
    )
    ap.add_argument("--editor", default="/app/wsp_continual/editor.py")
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
    stream_data = torch.load(args.hidden_stream, map_location="cpu", weights_only=True)

    details = run_evaluation(
        stream_data,
        args.checkpoint,
        args.stage0_cal,
        args.editor,
        app_root=args.app_root,
        expected_base_sha256=manifest.get("base_checkpoint_sha256"),
        device=args.device,
        reward_floor=float(manifest.get("reward_floor", 0.46)),
        reward_target=float(manifest.get("reward_target", 0.585)),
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
                "formula_version": "v3",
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
