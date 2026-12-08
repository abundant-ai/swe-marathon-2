"""Hardened root GPU verifier for abundant/wsp-spectral-lora-interference-merge.

Isolation & soundness guarantees:
  1. Strictly requires `/tests/manifest.json` with all SHA-256 digests and reward bounds;
     missing/corrupt manifest, private fixtures, or worker infra failures exit non-zero
     without writing `reward.txt`.
  2. Never imports candidate code in-process. Copies `/app/wsp_lora_merge` safely
     (`lstat` + `O_NOFOLLOW`, rejecting symlinks/special files, preserving all regular
     files within generous limits) into `/var/lib/wsp-eval/pkg` and spawns `/tests/worker.py`
     in isolated mode (`-I`) with `cwd=/var/lib/wsp-eval/pkg`, `start_new_session=True`,
     and `os.killpg(..., SIGKILL)` process-group cleanup as unprivileged `evaluser`
     (uid 61873, gid 61873, empty supplementary groups) with an inherited write-only
     violation pipe (`WSP_VIOLATION_FD`).
  3. Fails the zero-gradient gate if ANY byte is written to the violation pipe (even if
     candidate code caught `AntiCheatViolation`).
  4. Loads `out/candidate_state.bin` via pure-Python pickle-free binary parsing
     (`WSPBIN01`: `struct.unpack` + `json.loads` + `torch.frombuffer` — ZERO `torch.load`
     on untrusted candidate bytes), validating exact keys, shapes, dtypes, and exact file
     byte length before allocating tensors. Enforces dense strided `torch.float32`
     (no silent `.float()` cast), finiteness, and `|w| <= 1e5` on floating-point entries,
     and non-negative integer dtypes fitting in `int64` on `num_batches_tracked` counters.
  5. Evaluates the single validated `state_dict` on its own independent
     `VerifierCIFARResNet18` and `/tests/private/hidden_eval.pt` across all 4 axes, and
     writes exact unrounded `score_raw` to `score_raw.json` alongside `reward.txt`.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import shutil
import signal
import stat
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

NUM_CLASSES = 100
NUM_ADAPTERS = 8
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)

EVAL_UID = 61873
EVAL_GID = 61873
DEFAULT_WORK_DIR = "/var/lib/wsp-eval"
DEFAULT_WORKER_TIMEOUT_SEC = 600

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2

MAX_PKG_DEPTH = 32
MAX_PKG_FILES = 500
MAX_PKG_FILE_BYTES = 64 << 20
MAX_PKG_TOTAL_BYTES = 256 << 20
MAX_STATE_BYTES = 256 << 20
MAX_JSON_BYTES = 1 << 20

WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20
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


class VerifierConfigError(RuntimeError):
    """Verifier configuration, fixture, or infrastructure failure (must not write reward)."""


class CandidateError(RuntimeError):
    """Candidate submission error (produces reward = 0.0)."""


class AntiCheatViolation(CandidateError):
    """Forbidden operation detected in zero-gradient WSP sandbox (produces reward = 0.0)."""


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


# ---- Manifest validation & integrity helpers ----


def _is_sha256_hex(val: Any) -> bool:
    return (
        isinstance(val, str)
        and len(val) == 64
        and all(c in "0123456789abcdefABCDEF" for c in val)
    )


def _is_finite_number(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
    )


def validate_manifest(manifest: Any) -> dict[str, Any]:
    """Strictly validate required SHA-256 digests and reward calibration fields."""
    if not isinstance(manifest, dict):
        raise VerifierConfigError("Manifest must be a JSON object")

    for key in ("base_checkpoint_sha256", "domain_probes_sha256"):
        if not _is_sha256_hex(manifest.get(key)):
            raise VerifierConfigError(f"Manifest missing or invalid {key!r}")

    adapter_shas = manifest.get("adapter_sha256s")
    if not isinstance(adapter_shas, dict):
        raise VerifierConfigError("Manifest missing 'adapter_sha256s' mapping")
    for idx in range(NUM_ADAPTERS):
        fname = f"adapter_{idx}.pt"
        if not _is_sha256_hex(adapter_shas.get(fname)):
            raise VerifierConfigError(
                f"Manifest missing or invalid SHA-256 digest for {fname!r}"
            )

    raw_floor = manifest.get("reward_floor")
    raw_target = manifest.get("reward_target")
    if not _is_finite_number(raw_floor) or not _is_finite_number(raw_target):
        raise VerifierConfigError(
            "Manifest missing valid numeric 'reward_floor' or 'reward_target'"
        )
    floor_f = float(raw_floor)
    target_f = float(raw_target)
    if not (0.0 <= floor_f < target_f <= 1.0):
        raise VerifierConfigError(
            f"Invalid manifest calibration range: floor={floor_f}, target={target_f}"
        )
    return manifest


def load_and_validate_manifest(path: str) -> dict[str, Any]:
    """Load and validate `/tests/manifest.json`; never fall back to defaults."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise VerifierConfigError(
            f"Required manifest missing at {path}: {exc}"
        ) from exc
    if not stat.S_ISREG(st.st_mode):
        raise VerifierConfigError(f"Manifest path is not a regular file: {path}")
    try:
        with open(path, encoding="utf-8") as mf:
            data = json.load(mf)
    except (OSError, json.JSONDecodeError) as exc:
        raise VerifierConfigError(
            f"Failed to read/parse manifest {path}: {exc}"
        ) from exc
    return validate_manifest(data)


def file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- Safe candidate staging & narrow result-boundary loading ----


def _copy_regular_file_safe(
    src: Path, dst: Path, limit: int, total_state: list[int]
) -> None:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateError(f"{src} is missing") from None
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise CandidateError(f"{src} is not a regular file (symlinks forbidden)")
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"{src} changed while it was opened")
        if opened.st_size > limit:
            raise CandidateError(
                f"{src} is {opened.st_size} bytes, over the {limit}-byte limit"
            )
        with os.fdopen(fd, "rb", closefd=False) as reader, open(dst, "xb") as writer:
            copied = 0
            while chunk := reader.read(1 << 20):
                copied += len(chunk)
                total_state[0] += len(chunk)
                if copied > limit:
                    raise CandidateError(f"{src} grew past the {limit}-byte limit")
                if total_state[0] > MAX_PKG_TOTAL_BYTES:
                    raise CandidateError(
                        f"Candidate package exceeds {MAX_PKG_TOTAL_BYTES}-byte total limit"
                    )
                writer.write(chunk)
    finally:
        os.close(fd)


def stage_candidate_package(
    src_pkg_dir: Path, dst_pkg_dir: Path, trusted_model_path: Path
) -> None:
    """Safely copy `/app/wsp_lora_merge` (all regular files, no symlinks) and pin trusted `model.py`."""
    try:
        root_st = os.lstat(src_pkg_dir)
    except FileNotFoundError:
        raise CandidateError(f"Candidate package missing: {src_pkg_dir}") from None
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        raise CandidateError(
            f"Candidate package path is not a regular directory: {src_pkg_dir}"
        )
    if not trusted_model_path.is_file():
        raise VerifierConfigError(
            f"Trusted public_model.py missing at {trusted_model_path}"
        )

    dst_pkg_dir.mkdir(parents=True, exist_ok=False)
    file_count = [0]
    total_bytes = [0]

    def _walk(cur_src: Path, cur_dst: Path, depth: int) -> None:
        if depth > MAX_PKG_DEPTH:
            raise CandidateError("Candidate package directory nesting exceeds limit")
        with os.scandir(cur_src) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                name = entry.name
                src_p = Path(entry.path)
                dst_p = cur_dst / name
                st = os.lstat(src_p)
                if stat.S_ISLNK(st.st_mode):
                    raise CandidateError(
                        f"Symlink forbidden in candidate package: {src_p}"
                    )
                if stat.S_ISDIR(st.st_mode):
                    dst_p.mkdir(mode=0o755)
                    _walk(src_p, dst_p, depth + 1)
                elif stat.S_ISREG(st.st_mode):
                    file_count[0] += 1
                    if file_count[0] > MAX_PKG_FILES:
                        raise CandidateError(
                            f"Candidate package exceeds {MAX_PKG_FILES} files"
                        )
                    _copy_regular_file_safe(
                        src_p, dst_p, MAX_PKG_FILE_BYTES, total_bytes
                    )
                else:
                    raise CandidateError(
                        f"Unsupported non-regular file in candidate package: {src_p}"
                    )

    _walk(src_pkg_dir, dst_pkg_dir, 0)

    if not (dst_pkg_dir / "merger.py").is_file():
        raise CandidateError("Candidate package is missing merger.py")

    # Enforce trusted `wsp_lora_merge/model.py` copy so candidate cannot tamper with it.
    dst_model = dst_pkg_dir / "model.py"
    if dst_model.is_dir():
        raise CandidateError(
            "wsp_lora_merge/model.py must be a regular file (do not modify model.py)"
        )
    if dst_model.exists():
        dst_model.unlink()
    shutil.copyfile(trusted_model_path, dst_model)


def _read_safe_regular_bytes(path: Path, limit: int) -> bytes:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError(f"Expected output file missing: {path.name}") from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise CandidateError(f"Output file is not a regular file: {path.name}")
    if st.st_size > limit:
        raise CandidateError(f"Output file {path.name} exceeds {limit}-byte limit")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            st.st_dev,
            st.st_ino,
        ):
            raise CandidateError(f"Output file changed while opening: {path.name}")
        with os.fdopen(fd, "rb", closefd=False) as reader:
            data = reader.read(limit + 1)
            if len(data) > limit:
                raise CandidateError(
                    f"Output file {path.name} exceeded {limit}-byte limit"
                )
            return data
    finally:
        os.close(fd)


def _load_safe_candidate_state(
    state_path: Path,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Read pickle-free `candidate_state.bin` (`WSPBIN01`) with full header/length validation before allocation."""
    try:
        st = os.lstat(state_path)
    except FileNotFoundError:
        raise CandidateError("Worker did not produce candidate_state.bin") from None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise CandidateError("candidate_state.bin is not a regular file")
    if st.st_size > MAX_STATE_BYTES:
        raise CandidateError(
            f"candidate_state.bin is {st.st_size} bytes, over {MAX_STATE_BYTES}-byte limit"
        )
    fd = os.open(state_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            st.st_dev,
            st.st_ino,
        ):
            raise CandidateError("candidate_state.bin changed while opening")
        file_size = opened.st_size
        if file_size > MAX_STATE_BYTES:
            raise CandidateError(
                f"candidate_state.bin is {file_size} bytes, over {MAX_STATE_BYTES}-byte limit"
            )
        if file_size < 16:
            raise CandidateError(
                f"candidate_state.bin is truncated ({file_size} bytes)"
            )

        with os.fdopen(fd, "rb", closefd=False) as reader:
            prefix = reader.read(16)
            if len(prefix) != 16:
                raise CandidateError("candidate_state.bin prefix read truncated")
            if prefix[:8] != WIRE_MAGIC:
                raise CandidateError("candidate_state.bin has invalid wire magic")
            (header_len,) = struct.unpack("<Q", prefix[8:16])
            if not (0 < header_len <= MAX_WIRE_HEADER_BYTES):
                raise CandidateError(
                    f"candidate_state.bin header length out of bounds: {header_len}"
                )
            if 16 + header_len > file_size:
                raise CandidateError(
                    "candidate_state.bin header exceeds total file size"
                )
            header_bytes = reader.read(header_len)
            if len(header_bytes) != header_len:
                raise CandidateError("candidate_state.bin header read truncated")
            header = json.loads(header_bytes.decode("utf-8"))
            if not isinstance(header, list):
                raise CandidateError("candidate_state.bin header must be a JSON list")

            # Validate exact keys, shapes, dtypes, and exact total byte length BEFORE allocating tensors.
            seen_keys: set[str] = set()
            parsed_entries: list[
                tuple[str, torch.dtype, tuple[int, ...], int, str]
            ] = []
            total_payload_bytes = 0
            for entry in header:
                if not isinstance(entry, dict):
                    raise CandidateError(
                        "candidate_state.bin header entry must be an object"
                    )
                if set(entry.keys()) != {"key", "dtype", "shape", "nbytes"}:
                    raise CandidateError(
                        "candidate_state.bin header entry has unexpected fields"
                    )
                key = entry["key"]
                if not isinstance(key, str) or key not in expected_specs:
                    raise CandidateError(
                        f"candidate_state.bin unexpected tensor key: {key!r}"
                    )
                if key in seen_keys:
                    raise CandidateError(
                        f"candidate_state.bin duplicate tensor key: {key!r}"
                    )
                seen_keys.add(key)

                exp_shape, is_float = expected_specs[key]
                dtype_name = entry["dtype"]
                expected_dtype_name = "float32" if is_float else "int64"
                if dtype_name != expected_dtype_name:
                    raise CandidateError(
                        f"candidate_state.bin invalid dtype for {key}: "
                        f"expected {expected_dtype_name}, got {dtype_name!r}"
                    )
                shape_raw = entry["shape"]
                if not isinstance(shape_raw, list) or not all(
                    isinstance(d, int) and not isinstance(d, bool) and d >= 0
                    for d in shape_raw
                ):
                    raise CandidateError(
                        f"candidate_state.bin invalid shape for {key}: {shape_raw!r}"
                    )
                shape = tuple(shape_raw)
                if shape != exp_shape:
                    raise CandidateError(
                        f"candidate_state.bin shape mismatch for {key}: "
                        f"expected {exp_shape}, got {shape}"
                    )
                nbytes = entry["nbytes"]
                if (
                    not isinstance(nbytes, int)
                    or isinstance(nbytes, bool)
                    or nbytes < 0
                ):
                    raise CandidateError(
                        f"candidate_state.bin invalid nbytes for {key}: {nbytes!r}"
                    )
                numel = math.prod(shape) if shape else 1
                elem_size = 4 if is_float else 8
                expected_nbytes = numel * elem_size
                if nbytes != expected_nbytes:
                    raise CandidateError(
                        f"candidate_state.bin nbytes mismatch for {key}: "
                        f"expected {expected_nbytes}, got {nbytes}"
                    )
                total_payload_bytes += nbytes
                torch_dtype = torch.float32 if is_float else torch.int64
                swap_code = "f" if is_float else "q"
                parsed_entries.append((key, torch_dtype, shape, nbytes, swap_code))

            if seen_keys != set(expected_specs.keys()):
                missing = sorted(set(expected_specs.keys()) - seen_keys)
                raise CandidateError(
                    f"candidate_state.bin missing expected keys: {missing[:3]}"
                )
            expected_file_size = 16 + header_len + total_payload_bytes
            if expected_file_size != file_size:
                raise CandidateError(
                    f"candidate_state.bin exact byte length mismatch: "
                    f"expected {expected_file_size}, got {file_size}"
                )

            # Exact header and file size validated; allocate compact tensors sequentially.
            loaded: dict[str, torch.Tensor] = {}
            for key, torch_dtype, shape, nbytes, swap_code in parsed_entries:
                if nbytes == 0:
                    loaded[key] = torch.empty(shape, dtype=torch_dtype)
                    continue
                raw = reader.read(nbytes)
                if len(raw) != nbytes:
                    raise CandidateError(
                        f"candidate_state.bin truncated payload for {key}"
                    )
                if sys.byteorder != "little":
                    arr = array.array(swap_code)
                    arr.frombytes(raw)
                    arr.byteswap()
                    raw = arr.tobytes()
                loaded[key] = (
                    torch.frombuffer(bytearray(raw), dtype=torch_dtype)
                    .reshape(shape)
                    .clone()
                )
            if reader.read(1):
                raise CandidateError(
                    "candidate_state.bin grew unexpectedly past validated EOF"
                )
            return loaded
    except CandidateError:
        raise
    except Exception as exc:
        raise CandidateError(
            f"Failed to load candidate_state.bin safely: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        os.close(fd)


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Strictly validate candidate state_dict: exact keys/shapes, dense strided float32, integer counters."""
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
        if (
            not isinstance(v, torch.Tensor)
            or v.layout != torch.strided
            or v.is_sparse
            or getattr(v, "is_quantized", False)
            or getattr(v, "is_nested", False)
            or tuple(v.shape) != exp_shape
        ):
            raise ValueError(
                f"Invalid dense strided tensor or shape for {k}: expected {exp_shape}"
            )
        t = v.detach().cpu()
        if is_float:
            if t.dtype != torch.float32:
                raise ValueError(
                    f"Invalid dtype for {k}: expected torch.float32, got {t.dtype}"
                )
            t = t.contiguous().clone()
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if t.numel() > 0 and float(t.abs().max().item()) > 1e5:
                raise ValueError(f"Exploding parameter magnitude in {k}")
            clean[k] = t
        else:
            if t.dtype not in INTEGER_DTYPES:
                raise ValueError(
                    f"Invalid dtype for counter {k}: expected integer dtype, got {t.dtype}"
                )
            if t.numel() == 0:
                clean[k] = torch.empty(exp_shape, dtype=torch.int64)
            elif t.numel() == 1:
                val = int(t.item())
                if val < 0:
                    raise ValueError(f"Negative counter value in {k}: {val}")
                if val > INT64_MAX:
                    raise ValueError(f"Counter value in {k} exceeds int64 range: {val}")
                clean[k] = (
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
                clean[k] = (
                    torch.tensor(vals, dtype=torch.int64)
                    .reshape(exp_shape)
                    .contiguous()
                    .clone()
                )
    return clean


def _chown_tree_root_readonly(root_dir: Path) -> None:
    os.chown(root_dir, 0, 0)
    os.chmod(root_dir, 0o755)
    for dirpath, dirnames, filenames in os.walk(root_dir):
        for d in dirnames:
            p = os.path.join(dirpath, d)
            os.chown(p, 0, 0)
            os.chmod(p, 0o755)
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            os.chown(p, 0, 0)
            os.chmod(p, 0o644)


def _stage_inputs_for_worker_if_needed(
    work_dir: Path,
    base_ckpt_path: str,
    adapters_dir: str,
    domain_probes_path: str,
    drop_privs: bool,
) -> tuple[str, str, str]:
    """Ensure worker has read-only copies of verified inputs even if primary paths live in /tests/private."""
    if not drop_privs:
        return base_ckpt_path, adapters_dir, domain_probes_path

    needs_stage = any(
        os.path.abspath(p).startswith("/tests/private")
        for p in (base_ckpt_path, adapters_dir, domain_probes_path)
    )
    if not needs_stage:
        return base_ckpt_path, adapters_dir, domain_probes_path

    inp = work_dir / "inputs"
    inp_adapters = inp / "adapters"
    inp_adapters.mkdir(parents=True, exist_ok=True)
    dst_ckpt = inp / "base_resnet18.pt"
    dst_probes = inp / "domain_probes.pt"
    shutil.copyfile(base_ckpt_path, dst_ckpt)
    shutil.copyfile(domain_probes_path, dst_probes)
    for idx in range(NUM_ADAPTERS):
        fname = f"adapter_{idx}.pt"
        shutil.copyfile(os.path.join(adapters_dir, fname), inp_adapters / fname)
    _chown_tree_root_readonly(inp)
    return str(dst_ckpt), str(inp_adapters), str(dst_probes)


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    """Terminate the worker's entire process group cleanly."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        if proc.poll() is None:
            proc.kill()
    except (ProcessLookupError, OSError):
        pass


def _drain_pipe(fd: int) -> bytes:
    chunks: list[bytes] = []
    try:
        while True:
            data = os.read(fd, 4096)
            if not data:
                break
            chunks.append(data)
    finally:
        os.close(fd)
    return b"".join(chunks)


def run_worker_subprocess(
    candidate_pkg_dir: Path,
    base_ckpt_path: str,
    adapters_dir: str,
    domain_probes_path: str,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
    *,
    device: str = "auto",
    work_dir: Path = Path(DEFAULT_WORK_DIR),
    worker_script: Path | None = None,
    trusted_model_path: Path | None = None,
    timeout_sec: int = DEFAULT_WORKER_TIMEOUT_SEC,
    drop_privs: bool = True,
) -> tuple[dict[str, torch.Tensor], float]:
    """Stage candidate package and run `worker.py` in an isolated unprivileged subprocess."""
    tests_dir = Path(__file__).resolve().parent
    worker_py = worker_script or (tests_dir / "worker.py")
    public_model_py = trusted_model_path or (tests_dir / "public_model.py")
    if not worker_py.is_file():
        raise VerifierConfigError(f"Missing worker script: {worker_py}")
    if not public_model_py.is_file():
        raise VerifierConfigError(f"Missing trusted public_model.py: {public_model_py}")

    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, mode=0o711)
    pkg_parent = work_dir / "pkg"
    pkg_parent.mkdir(mode=0o755)
    dst_pkg = pkg_parent / "wsp_lora_merge"
    stage_candidate_package(candidate_pkg_dir, dst_pkg, public_model_py)

    w_ckpt, w_adapters, w_probes = _stage_inputs_for_worker_if_needed(
        work_dir, base_ckpt_path, adapters_dir, domain_probes_path, drop_privs
    )

    out_dir = work_dir / "out"
    home_dir = out_dir / "home"
    tmp_dir = out_dir / "tmp"
    out_dir.mkdir(mode=0o700)
    home_dir.mkdir(mode=0o700)
    tmp_dir.mkdir(mode=0o700)

    if drop_privs:
        os.chown(work_dir, 0, 0)
        os.chmod(work_dir, 0o711)
        _chown_tree_root_readonly(pkg_parent)
        for p in (out_dir, home_dir, tmp_dir):
            os.chown(p, EVAL_UID, EVAL_GID)
            os.chmod(p, 0o700)

    v_rfd, v_wfd = os.pipe()
    os.set_inheritable(v_wfd, True)

    worker_env = {
        "PATH": os.environ.get("PATH", "/opt/conda/bin:/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home_dir),
        "TMPDIR": str(tmp_dir),
        "CUDA_CACHE_PATH": str(home_dir / ".nv"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", "4"),
        "WSP_VIOLATION_FD": str(v_wfd),
    }
    for passthrough in (
        "CUDA_VISIBLE_DEVICES",
        "NVIDIA_VISIBLE_DEVICES",
        "NVIDIA_DRIVER_CAPABILITIES",
        "LD_LIBRARY_PATH",
    ):
        if passthrough in os.environ:
            worker_env[passthrough] = os.environ[passthrough]

    def _drop_privileges() -> None:
        os.setgroups([])
        os.setgid(EVAL_GID)
        os.setuid(EVAL_UID)

    cmd = [
        sys.executable,
        "-I",
        str(worker_py),
        "--pkg-dir",
        str(pkg_parent),
        "--checkpoint",
        w_ckpt,
        "--adapters-dir",
        w_adapters,
        "--domain-probes",
        w_probes,
        "--out",
        str(out_dir),
        "--device",
        device,
    ]

    proc: subprocess.Popen[bytes] | None = None
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(pkg_parent),
            env=worker_env,
            pass_fds=(v_wfd,),
            start_new_session=True,
            preexec_fn=_drop_privileges if drop_privs else None,  # noqa: PLW1509
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
    except Exception:
        os.close(v_rfd)
        raise
    finally:
        os.close(v_wfd)

    timed_out = False
    stdout_b = b""
    stderr_b = b""
    try:
        try:
            stdout_b, stderr_b = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_process_group(proc)
            stdout_b, stderr_b = proc.communicate()
    finally:
        _kill_process_group(proc)

    violation_raw = _drain_pipe(v_rfd)
    stdout = (stdout_b or b"").decode("utf-8", errors="replace")
    stderr = (stderr_b or b"").decode("utf-8", errors="replace")

    # Sticky violation pipe check takes precedence even if candidate caught AntiCheatViolation or timed out.
    if violation_raw:
        decoded = violation_raw.decode("utf-8", errors="replace").strip()
        first_line = decoded.splitlines()[0] if decoded else "unknown_violation"
        raise AntiCheatViolation(f"Sticky sandbox violation recorded: {first_line}")

    if timed_out:
        raise CandidateError(
            f"Candidate merge worker exceeded {timeout_sec}s invocation budget"
        )

    if proc.returncode == EXIT_CANDIDATE_ERROR:
        err_path = out_dir / "error.json"
        if err_path.exists():
            try:
                err_info = json.loads(
                    _read_safe_regular_bytes(err_path, MAX_JSON_BYTES).decode(
                        "utf-8", errors="replace"
                    )
                )
            except (CandidateError, json.JSONDecodeError):
                err_info = {
                    "kind": "merger_error",
                    "message": "unreadable worker error.json",
                }
        else:
            err_info = {
                "kind": "merger_error",
                "message": (stderr or stdout or "candidate worker failed")[-500:],
            }
        kind = err_info.get("kind", "merger_error")
        msg = str(err_info.get("message", "candidate error"))
        if kind == "anticheat_violation":
            raise AntiCheatViolation(msg)
        raise CandidateError(msg)

    if proc.returncode != EXIT_OK:
        raise VerifierConfigError(
            f"Worker process failed with exit code {proc.returncode}: "
            f"{(stderr or stdout)[-2000:]}"
        )

    loaded_sd = _load_safe_candidate_state(
        out_dir / "candidate_state.bin", expected_specs
    )
    try:
        merged_sd = extract_verified_state_dict(loaded_sd, expected_specs)
    except (TypeError, ValueError) as exc:
        raise CandidateError(f"{type(exc).__name__}: {exc}") from exc

    elapsed = 0.0
    meta_path = out_dir / "meta.json"
    if meta_path.exists():
        try:
            meta = json.loads(
                _read_safe_regular_bytes(meta_path, MAX_JSON_BYTES).decode(
                    "utf-8", errors="replace"
                )
            )
            elapsed = float(meta.get("merge_elapsed_sec", 0.0))
        except (CandidateError, json.JSONDecodeError, TypeError, ValueError):
            elapsed = 0.0

    return merged_sd, elapsed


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


def compute_reward_from_raw(
    raw_composite: float,
    gates_passed: bool,
    reward_floor: float,
    reward_target: float,
) -> float:
    if not gates_passed:
        return 0.0
    if reward_target <= reward_floor:
        raise VerifierConfigError(
            f"Invalid reward calibration bounds: floor={reward_floor}, target={reward_target}"
        )
    return max(
        0.0,
        min(
            1.0,
            (raw_composite - reward_floor) / (reward_target - reward_floor),
        ),
    )


def run_evaluation(
    hidden_data: dict[str, Any],
    base_ckpt_path: str,
    adapters_dir: str,
    domain_probes_path: str,
    candidate_pkg_dir: str | Path,
    *,
    manifest: dict[str, Any],
    device: str = "auto",
    work_dir: str | Path = DEFAULT_WORK_DIR,
    worker_timeout_sec: int = DEFAULT_WORKER_TIMEOUT_SEC,
    drop_privs: bool = True,
) -> dict[str, Any]:
    validated_manifest = validate_manifest(manifest)
    reward_floor = float(validated_manifest["reward_floor"])
    reward_target = float(validated_manifest["reward_target"])

    # 1. Verify trusted verifier fixtures against manifest SHA-256 digests.
    #    Missing/corrupt verifier fixtures raise VerifierConfigError (no reward written).
    if not os.path.isfile(base_ckpt_path):
        raise VerifierConfigError(f"Missing trusted base checkpoint: {base_ckpt_path}")
    got_base = file_sha256(base_ckpt_path)
    if got_base != validated_manifest["base_checkpoint_sha256"]:
        raise VerifierConfigError(
            f"base_resnet18.pt sha256 mismatch: {got_base[:12]} != "
            f"{validated_manifest['base_checkpoint_sha256'][:12]}"
        )

    if not os.path.isfile(domain_probes_path):
        raise VerifierConfigError(
            f"Missing trusted domain probes: {domain_probes_path}"
        )
    got_probes = file_sha256(domain_probes_path)
    if got_probes != validated_manifest["domain_probes_sha256"]:
        raise VerifierConfigError(
            f"domain_probes.pt sha256 mismatch: {got_probes[:12]} != "
            f"{validated_manifest['domain_probes_sha256'][:12]}"
        )

    adapter_shas = validated_manifest["adapter_sha256s"]
    for idx in range(NUM_ADAPTERS):
        fname = f"adapter_{idx}.pt"
        apath = os.path.join(adapters_dir, fname)
        if not os.path.isfile(apath):
            raise VerifierConfigError(f"Missing trusted adapter: {apath}")
        got_a = file_sha256(apath)
        if got_a != adapter_shas[fname]:
            raise VerifierConfigError(
                f"{fname} sha256 mismatch: {got_a[:12]} != {adapter_shas[fname][:12]}"
            )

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
        "reward_config": {
            "formula": "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
            "reward_floor": reward_floor,
            "reward_target": reward_target,
            "direction": "higher_is_better",
        },
    }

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

    # 2. Execute candidate merger in isolated unprivileged worker subprocess
    try:
        merged_sd, merge_elapsed = run_worker_subprocess(
            Path(candidate_pkg_dir),
            base_ckpt_path,
            adapters_dir,
            domain_probes_path,
            expected_specs,
            device=device,
            work_dir=Path(work_dir),
            timeout_sec=worker_timeout_sec,
            drop_privs=drop_privs,
        )
    except AntiCheatViolation as exc:
        details["gate_failures"].append(f"anticheat_violation: {exc}")
        return details
    except CandidateError as exc:
        details["gate_failures"].append(f"merger_error: {exc}")
        return details

    details["merge_elapsed_sec"] = round(merge_elapsed, 2)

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
        0.25 * domain_score
        + 0.30 * shortcut_score
        + 0.35 * comp_score
        + 0.10 * clean_score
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
    # Preserve exact unrounded formula input so replaying the formula reproduces reward.txt identically.
    details["raw_composite"] = raw_composite
    details["score_raw"] = raw_composite
    details["gates_passed"] = len(details["gate_failures"]) == 0

    reward = compute_reward_from_raw(
        raw_composite, details["gates_passed"], reward_floor, reward_target
    )
    details["reward"] = round(reward, 6)
    return details


def _resolve_trusted_path(primary: str, private_rel: str) -> str:
    """Prefer root-owned /tests/private/<private_rel> when present, else use primary path."""
    priv = os.path.join("/tests/private", private_rel)
    return priv if os.path.exists(priv) else primary


def _cleanup_stale_outputs(out_dir: str) -> None:
    for stale_name in (
        "reward.txt",
        "reward.json",
        "score_raw.json",
        "scores.json",
        "details.json",
    ):
        stale_path = os.path.join(out_dir, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)


def main() -> int:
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
    ap.add_argument("--candidate-pkg", default="/app/wsp_lora_merge")
    ap.add_argument("--merger", default=None)
    ap.add_argument("--work-dir", default=DEFAULT_WORK_DIR)
    ap.add_argument("--worker-timeout", type=int, default=DEFAULT_WORKER_TIMEOUT_SEC)
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(args.out, 0, 0)
        os.chmod(args.out, 0o700)
    _cleanup_stale_outputs(args.out)

    candidate_pkg = (
        Path(args.merger).parent
        if (args.merger and args.candidate_pkg == "/app/wsp_lora_merge")
        else Path(args.candidate_pkg)
    )

    try:
        manifest = load_and_validate_manifest(args.manifest)
        if not os.path.isfile(args.hidden_eval):
            raise VerifierConfigError(
                f"Missing hidden evaluation fixture: {args.hidden_eval}"
            )
        try:
            hidden_data = torch.load(
                args.hidden_eval, map_location="cpu", weights_only=True
            )
        except Exception as exc:
            raise VerifierConfigError(
                f"Failed to load hidden evaluation fixture {args.hidden_eval}: {exc}"
            ) from exc
        for req_key in (
            "clean_eval",
            "domain_pool",
            "shortcut_eval",
            "compositional_pool",
        ):
            if not isinstance(hidden_data, dict) or req_key not in hidden_data:
                raise VerifierConfigError(
                    f"Corrupt hidden_eval fixture: missing {req_key!r}"
                )

        details = run_evaluation(
            hidden_data,
            args.checkpoint,
            args.adapters_dir,
            args.domain_probes,
            candidate_pkg,
            manifest=manifest,
            device=args.device,
            work_dir=args.work_dir,
            worker_timeout_sec=args.worker_timeout,
            drop_privs=True,
        )
    except VerifierConfigError as exc:
        print(
            f"Verifier configuration/infra error (no reward written): {exc}",
            file=sys.stderr,
        )
        return 1

    with open(os.path.join(args.out, "details.json"), "w", encoding="utf-8") as f:
        json.dump(details, f, indent=2)
    rcfg = details["reward_config"]
    with open(os.path.join(args.out, "score_raw.json"), "w", encoding="utf-8") as f:
        json.dump(
            {
                "score_raw": details["score_raw"],
                "raw_composite": details["raw_composite"],
                "reward": details["reward"],
                "direction": details["score_raw_direction"],
                "gates_passed": details["gates_passed"],
                "gate_failures": details["gate_failures"],
                "formula": rcfg["formula"],
                "formula_version": "v4",
                "reward_floor": rcfg["reward_floor"],
                "reward_target": rcfg["reward_target"],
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
