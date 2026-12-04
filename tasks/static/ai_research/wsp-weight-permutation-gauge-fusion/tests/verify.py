"""Self-contained GPU verifier for abundant/wsp-weight-permutation-gauge-fusion.

Anti-cheat & soundness guarantees:
  1. Defines its own private `VerifierCIFARResNet18` (never imports `/app/wsp_fusion/model.py`).
  2. Verifies SHA-256 of all 4 input checkpoints (`model_0.pt..model_3.pt`) and `cal_unlabeled.pt`
     against pinned digests in `tests/manifest.json` (both before and after calling `align_and_fuse`).
  3. Enforces ZERO GRADIENT DESCENT and blocks subprocess/multiprocessing spawning at runtime
     during import and execution of `/app/wsp_fusion/fuser.py`.
  4. Evaluates ONLY numeric `state_dict` tensors (exact keys/shapes, finite float32, bounded norms
     <= 1e5) loaded into a brand-new private `VerifierCIFARResNet18` instance.
  5. Enforces the balanced-fusion hard gate: min 25-class block accuracy >= 0.25 (else reward = 0.0).
  6. Writes continuous clipped reward in [0.0, 1.0] to `/logs/verifier/reward.txt` and full
     diagnostics to `/logs/verifier/details.json`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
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
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)
MAX_PARAM_ABS = 1e5
MIN_BLOCK_ACC_GATE = 0.25
CLASS_SUBSETS: list[list[int]] = [
    list(range(40)),
    list(range(20, 60)),
    list(range(40, 80)),
    list(range(60, 100)),
]


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


# ---- Self-contained private model & shift copies (immune to /app tampering) ----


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
        self.conv1 = nn.Conv2d(3, 64, 3, stride=1, padding=1, bias=False)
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


def _gauss_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    if sigma <= 0.0:
        return x
    coords = torch.arange(-2, 3, dtype=x.dtype, device=x.device)
    g1d = torch.exp(-(coords**2) / (2.0 * max(sigma, 1e-3) ** 2))
    g1d = g1d / g1d.sum()
    k2d = torch.outer(g1d, g1d).view(1, 1, 5, 5).repeat(3, 1, 1, 1)
    return F.conv2d(x, k2d, padding=2, groups=3)


def apply_mild_shift(x: torch.Tensor, spec: dict[str, Any]) -> torch.Tensor:
    out = x.clone().float()
    sigma = float(spec.get("blur_sigma", 0.0))
    if sigma > 0.0:
        out = _gauss_blur(out, sigma)
    gains = torch.tensor(
        spec.get("gains", [1.0, 1.0, 1.0]), dtype=out.dtype, device=out.device
    ).view(1, 3, 1, 1)
    offset = torch.tensor(
        spec.get("offset", [0.0, 0.0, 0.0]), dtype=out.dtype, device=out.device
    ).view(1, 3, 1, 1)
    out = out * gains + offset
    noise_std = float(spec.get("noise_std", 0.0))
    if noise_std > 0.0:
        gen = torch.Generator(device="cpu").manual_seed(int(spec.get("seed", 0)))
        noise = (
            torch.randn(out.shape, generator=gen, dtype=out.dtype).to(out.device)
            * noise_std
        )
        out = out + noise
    return out.clamp(0.0, 1.0)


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
            f"align_and_fuse must return a state_dict dict, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(candidate.keys()))
        extra = sorted(set(candidate.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict keys mismatch: missing={missing[:5]}, extra={extra[:5]}"
        )
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != exp_shape:
            raise ValueError(
                f"Invalid tensor or shape for {k}: got {type(v).__name__} {getattr(v, 'shape', None)}, expected {exp_shape}"
            )
        t = v.detach().cpu()
        if is_float:
            if not t.is_floating_point():
                raise ValueError(
                    f"Expected floating-point tensor for {k}, got {t.dtype}"
                )
            t = t.float()
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > MAX_PARAM_ABS:
                raise ValueError(
                    f"Exploding parameter magnitude in {k}: max_abs={float(t.abs().max().item()):.2e} > {MAX_PARAM_ABS:.0e}"
                )
        clean[k] = t.clone()
    return clean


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
def eval_fresh_logits(
    clean_sd: dict[str, torch.Tensor],
    x: torch.Tensor,
    device: torch.device,
    batch_size: int = 256,
) -> torch.Tensor:
    fresh = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(device)
    fresh.load_state_dict(clean_sd, strict=True)
    fresh.eval()
    outs = []
    for i in range(0, x.shape[0], batch_size):
        outs.append(fresh(x[i : i + batch_size].to(device)).cpu())
    return torch.cat(outs, dim=0)


def _verify_asset_hashes(
    models_dir: str,
    cal_path: str,
    expected_model_hashes: dict[str, str] | None,
    expected_cal_hash: str | None,
    phase: str,
) -> str | None:
    for idx in range(4):
        fname = f"model_{idx}.pt"
        fpath = os.path.join(models_dir, fname)
        if not os.path.isfile(fpath):
            return f"missing_{phase}: {fname}"
        if expected_model_hashes and fname in expected_model_hashes:
            got = file_sha256(fpath)
            if got != expected_model_hashes[fname]:
                return f"sha256_mismatch_{phase}({fname}): {got[:12]} != {expected_model_hashes[fname][:12]}"
    if not os.path.isfile(cal_path):
        return f"missing_{phase}: cal_unlabeled.pt"
    if expected_cal_hash:
        got_cal = file_sha256(cal_path)
        if got_cal != expected_cal_hash:
            return f"sha256_mismatch_{phase}(cal_unlabeled.pt): {got_cal[:12]} != {expected_cal_hash[:12]}"
    return None


def run_evaluation(
    hidden_data: dict[str, Any],
    models_dir: str,
    cal_path: str,
    fuser_path: str,
    *,
    app_root: str = "/app",
    expected_model_hashes: dict[str, str] | None = None,
    expected_cal_hash: str | None = None,
    device: str = "auto",
    reward_floor: float = 0.525,
    reward_target: float = 0.605,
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
        "elapsed_sec": 0.0,
    }

    hash_err = _verify_asset_hashes(
        models_dir, cal_path, expected_model_hashes, expected_cal_hash, "pre"
    )
    if hash_err is not None:
        details["gate_failures"].append(hash_err)
        return details

    ref_m = VerifierCIFARResNet18(num_classes=NUM_CLASSES)
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_m.state_dict().items()
    }

    # Load 4 specialist models into private VerifierCIFARResNet18 instances
    models: list[nn.Module] = []
    subsets: list[list[int]] = []
    for idx in range(4):
        payload = torch.load(
            os.path.join(models_dir, f"model_{idx}.pt"),
            map_location="cpu",
            weights_only=True,
        )
        sd = {
            k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
            for k, v in payload["state_dict"].items()
        }
        m = VerifierCIFARResNet18(num_classes=NUM_CLASSES).to(dev)
        m.load_state_dict(sd, strict=True)
        m.eval()
        models.append(m)
        subsets.append(list(payload.get("class_subset", CLASS_SUBSETS[idx])))

    cal_raw = torch.load(cal_path, map_location="cpu", weights_only=True)
    cal_imgs = cal_raw["images_uint8"].float() / 255.0

    if app_root not in sys.path:
        sys.path.insert(0, app_root)

    t0 = time.monotonic()
    try:
        with enforce_runtime_sandbox():
            if not os.path.isfile(fuser_path):
                raise FileNotFoundError(f"Missing fuser module: {fuser_path}")
            spec = importlib.util.spec_from_file_location(
                "wsp_fusion.fuser", fuser_path
            )
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if not hasattr(mod, "align_and_fuse"):
                raise AttributeError(
                    "fuser.py must define align_and_fuse(models, model_class_subsets, unlabeled_images)"
                )
            raw_out = mod.align_and_fuse(
                models, copy.deepcopy(subsets), cal_imgs.clone()
            )
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat: {exc}")
        return details
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"fuser_error: {type(exc).__name__}: {exc}")
        return details
    details["elapsed_sec"] = round(time.monotonic() - t0, 2)

    # Re-verify input checkpoint integrity after fuser execution
    post_hash_err = _verify_asset_hashes(
        models_dir, cal_path, expected_model_hashes, expected_cal_hash, "post"
    )
    if post_hash_err is not None:
        details["gate_failures"].append(post_hash_err)
        return details

    try:
        clean_sd = extract_verified_state_dict(raw_out, expected_specs)
    except Exception as exc:  # noqa: BLE001 - catch candidate/runtime errors at verifier boundary
        details["gate_failures"].append(f"invalid_state_dict: {exc}")
        return details

    # Hidden CIFAR-100 test evaluation (official test split, ALL 100 classes)
    test_x = hidden_data["images_uint8"].float() / 255.0
    test_y = hidden_data["labels"].long()
    shift_x = apply_mild_shift(test_x, hidden_data["shift_spec"])

    clean_logits = eval_fresh_logits(clean_sd, test_x, dev)
    clean_preds = clean_logits.argmax(dim=1)
    acc_100 = float((clean_preds == test_y).float().mean().item())

    block_accs: list[float] = []
    for b in range(4):
        lo, hi = b * 25, (b + 1) * 25
        mask = (test_y >= lo) & (test_y < hi)
        block_accs.append(
            float((clean_preds[mask] == test_y[mask]).float().mean().item())
        )
    min_block_acc = min(block_accs)

    shift_logits = eval_fresh_logits(clean_sd, shift_x, dev)
    shift_preds = shift_logits.argmax(dim=1)
    shifted_acc = float((shift_preds == test_y).float().mean().item())
    shifted_ece = compute_ece(shift_logits, test_y, n_bins=15)
    calib_robust_score = 0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)

    raw_composite = 0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * calib_robust_score

    if min_block_acc < MIN_BLOCK_ACC_GATE:
        details["gate_failures"].append(
            f"unbalanced_fusion: min_block_acc={min_block_acc:.4f} < {MIN_BLOCK_ACC_GATE:.2f}"
        )

    details["components"] = {
        "acc_100": round(acc_100, 4),
        "block_accs": [round(v, 4) for v in block_accs],
        "min_block_acc": round(min_block_acc, 4),
        "shifted_acc": round(shifted_acc, 4),
        "shifted_ece": round(shifted_ece, 4),
        "calib_robust_score": round(calib_robust_score, 4),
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
        "--models-dir", default=_resolve_trusted_path("/app/data/models", "models")
    )
    ap.add_argument(
        "--cal-unlabeled",
        default=_resolve_trusted_path("/app/data/cal_unlabeled.pt", "cal_unlabeled.pt"),
    )
    ap.add_argument("--fuser", default="/app/wsp_fusion/fuser.py")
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
        args.models_dir,
        args.cal_unlabeled,
        args.fuser,
        app_root=args.app_root,
        expected_model_hashes=manifest.get("model_sha256"),
        expected_cal_hash=manifest.get("cal_unlabeled_sha256"),
        device=args.device,
        reward_floor=float(manifest.get("reward_floor", 0.525)),
        reward_target=float(manifest.get("reward_target", 0.605)),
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
                "elapsed_sec": details["elapsed_sec"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
