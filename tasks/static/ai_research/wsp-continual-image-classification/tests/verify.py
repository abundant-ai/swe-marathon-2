"""Self-contained 10-stage GPU streaming verifier for wsp-continual-image-classification.

Privilege-separated supervisor architecture:
  1. Runs as root, verifies `tests/manifest.json` and trusted `/tests/private/*` fixtures,
     and defines its own `VerifierCIFARResNet18` (never imports candidate code in root).
  2. Safely stages `/app/wsp_continual` (all regular files preserved, no symlinks, trusted
     `model.py` and `stream_types.py`) into a read-only root-owned staging dir and launches a
     persistent unprivileged `worker.py` subprocess as `evaluser` (uid 61873) with isolated
     Python (`-I`) in its own process group (`start_new_session=True`, `cwd=pkg_dir`).
  3. Sends ONLY approved public/stage tensors over a pickle-free `WSPBIN01` raw binary wire
     format through root-owned `/var/lib/wsp-eval/req` (while `evaluser` writes responses only
     to `/var/lib/wsp-eval/out`), installs the sticky zero-gradient & process guard BEFORE any
     candidate package import, and enforces a full-traversal 24 MiB backing-storage memory cap.
  4. Validates returned `state_dict` tensors strictly (exact keys/shapes, dense strided
     `torch.float32` with finite values `|w| <= 1e5`, dense strided non-negative integer
     fitting in `int64` for BatchNorm `num_batches_tracked`) BEFORE tensor allocation and
     evaluates them in root inside a fresh `VerifierCIFARResNet18`.
  5. Separates candidate contract failures (reward `0.0`) from verifier infrastructure errors
     (non-zero exit with no `reward.txt`), and writes exact unrounded `score_raw` to
     `/logs/verifier/score_raw.json`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

from worker import (
    AntiCheatViolation,
    canonicalize_int_tensor,
    enforce_runtime_sandbox,
    measure_editor_tensor_bytes,
    read_tensor_bundle,
    write_tensor_bundle,
)

__all__ = [
    "MAX_CANDIDATE_FILES",
    "MAX_CANDIDATE_FILE_BYTES",
    "MAX_CANDIDATE_TOTAL_BYTES",
    "MAX_EDITOR_TENSOR_BYTES",
    "MAX_FLOAT_ABS",
    "NUM_BASE_CLASSES",
    "NUM_TOTAL_CLASSES",
    "AntiCheatViolation",
    "CandidateContractError",
    "VerifierCIFARResNet18",
    "VerifierInfraError",
    "apply_corruption",
    "canonicalize_int_tensor",
    "compute_cil_score",
    "enforce_runtime_sandbox",
    "eval_fresh_accuracy",
    "extract_verified_state_dict",
    "file_sha256",
    "measure_editor_tensor_bytes",
    "read_tensor_bundle",
    "run_evaluation",
    "write_tensor_bundle",
]

NUM_BASE_CLASSES = 40
NUM_TOTAL_CLASSES = 81
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)
MAX_EDITOR_TENSOR_BYTES = 24 * 1024 * 1024  # 24 MiB compact state cap
MAX_FLOAT_ABS = 1e5
MAX_CANDIDATE_FILE_BYTES = 64 * 1024 * 1024
MAX_CANDIDATE_TOTAL_BYTES = 256 * 1024 * 1024
MAX_CANDIDATE_FILES = 500
MAX_RESP_BYTES = 128 * 1024 * 1024
WORKER_CALL_TIMEOUT_SEC = 300.0
EVAL_UID = 61873
EVAL_GID = 61873
WORK_ROOT_DEFAULT = Path("/var/lib/wsp-eval")

_PUBLIC_STAGE_DESCRIPTIONS: dict[str, str] = {
    "stage_1_defocus_shot_noise": (
        "Stage 1: Unlabeled streaming TTA (optical defocus blur and shot noise)."
    ),
    "stage_2_spectral_gamma_collapse": (
        "Stage 2: Unlabeled streaming TTA (spectral RGB rotation and gamma/contrast collapse)."
    ),
    "stage_3_motion_dead_sensor": (
        "Stage 3: Unlabeled streaming TTA (motion blur, channel gain drift, and dead-sensor speckles)."
    ),
    "stage_4_noniid_correlated_mixed": (
        "Stage 4: Unlabeled non-IID temporally correlated streaming TTA under domain shift."
    ),
    "stage_5_cil_session_1": (
        "Stage 5: Class-incremental session 1 (clean images, 10 unseen classes)."
    ),
    "stage_6_cil_session_2": (
        "Stage 6: Class-incremental session 2 (domain-shifted images, 10 unseen classes)."
    ),
    "stage_7_cil_session_3": (
        "Stage 7: Class-incremental session 3 (clean images, 10 unseen classes)."
    ),
    "stage_8_cil_session_4": (
        "Stage 8: Class-incremental session 4 (domain-shifted images, 10 unseen classes)."
    ),
    "stage_9_inspection_rule_revision": (
        "Stage 9: Continual visual inspection rule revision (anomalous defect routing to class 80)."
    ),
}


def _public_stage_description(stage_dict: dict[str, Any], mode: str) -> str:
    """Return an explicitly public callback description with no private shift parameters."""
    sid = str(stage_dict.get("stage_id", ""))
    if sid in _PUBLIC_STAGE_DESCRIPTIONS:
        return _PUBLIC_STAGE_DESCRIPTIONS[sid]
    if mode == "unlabeled_tta":
        return (
            "Unlabeled non-IID streaming TTA stage."
            if stage_dict.get("non_iid")
            else "Unlabeled streaming TTA stage."
        )
    if mode == "class_incremental":
        return "Class-incremental continual learning session."
    if mode == "rule_revision":
        return "Continual visual inspection rule revision stage."
    return "Evaluation stage."


class CandidateContractError(RuntimeError):
    """Candidate violated a task contract or failed during callback execution (reward = 0.0)."""


class VerifierInfraError(RuntimeError):
    """Verifier-side fixture, manifest, GPU, or supervisor error (exit non-zero, no reward)."""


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


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Strictly require and validate the verifier manifest."""
    path = Path(manifest_path)
    if not path.is_file():
        raise VerifierInfraError(f"Missing required manifest: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise VerifierInfraError(f"Corrupt manifest {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise VerifierInfraError(f"Manifest {path} must be a JSON object")
    sha = data.get("base_checkpoint_sha256")
    if not isinstance(sha, str) or len(sha) != 64:
        raise VerifierInfraError("Manifest missing valid 64-hex base_checkpoint_sha256")
    floor = data.get("reward_floor")
    target = data.get("reward_target")
    if (
        not isinstance(floor, (int, float))
        or not isinstance(target, (int, float))
        or not math.isfinite(floor)
        or not math.isfinite(target)
        or not (0.0 <= float(floor) < float(target) <= 1.0)
    ):
        raise VerifierInfraError(
            f"Manifest has invalid reward bounds: floor={floor!r}, target={target!r}"
        )
    return data


def _copy_regular_file(src: Path, dst: Path, limit: int) -> int:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateContractError(f"Missing candidate file: {src}") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateContractError(f"Candidate path is not a regular file: {src}")
    if before.st_size > limit:
        raise CandidateContractError(
            f"Candidate file {src.name} exceeds {limit}-byte limit"
        )
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateContractError(f"Candidate file changed during open: {src}")
        if opened.st_size > limit:
            raise CandidateContractError(
                f"Candidate file {src.name} exceeds {limit}-byte limit"
            )
        dst.parent.mkdir(parents=True, exist_ok=True)
        copied = 0
        with os.fdopen(fd, "rb", closefd=False) as reader, open(dst, "wb") as writer:
            while chunk := reader.read(1 << 20):
                copied += len(chunk)
                if copied > limit:
                    raise CandidateContractError(
                        f"Candidate file {src.name} grew past {limit}-byte limit"
                    )
                writer.write(chunk)
        return copied
    finally:
        os.close(fd)


def _stage_candidate_package(
    pkg_dst: Path,
    *,
    app_root: str,
    editor_path: str,
    drop_privileges: bool,
) -> None:
    """Safely stage candidate `wsp_continual` package with trusted `model.py` & `stream_types.py`.

    Preserves all regular candidate files (including `.pyc` or `.pytest_cache` assets),
    rejects symlinks via `lstat`/`O_NOFOLLOW`, and enforces per-file, total-byte, and
    file-count limits.
    """
    pkg_src = Path(app_root) / "wsp_continual"
    target_pkg = pkg_dst / "wsp_continual"
    target_pkg.mkdir(parents=True, exist_ok=True)

    ed_src = Path(editor_path)
    total_copied = 0
    file_count = 0

    if pkg_src.exists():
        info = os.lstat(pkg_src)
        if not stat.S_ISDIR(info.st_mode):
            raise CandidateContractError(
                f"Candidate package {pkg_src} is not a real directory"
            )
        for root_str, dirs, files in os.walk(pkg_src, followlinks=False):
            root_p = Path(root_str)
            rel_dir = root_p.relative_to(pkg_src)
            clean_dirs = []
            for d in sorted(dirs):
                d_info = os.lstat(root_p / d)
                if stat.S_ISLNK(d_info.st_mode):
                    raise CandidateContractError(
                        f"Symlink directory not allowed in candidate package: {rel_dir / d}"
                    )
                if not stat.S_ISDIR(d_info.st_mode):
                    raise CandidateContractError(
                        f"Non-directory entry in candidate package: {rel_dir / d}"
                    )
                clean_dirs.append(d)
            dirs[:] = clean_dirs

            for fname in sorted(files):
                rel_file = rel_dir / fname
                rel_posix = rel_file.as_posix()
                # Trusted public contracts are always supplied from /tests/;
                # editor.py is copied explicitly from `editor_path` below so it is counted once.
                if rel_posix in ("model.py", "stream_types.py", "editor.py"):
                    continue
                file_count += 1
                if file_count > MAX_CANDIDATE_FILES:
                    raise CandidateContractError(
                        f"Candidate package exceeds {MAX_CANDIDATE_FILES}-file limit"
                    )
                copied = _copy_regular_file(
                    root_p / fname,
                    target_pkg / rel_file,
                    MAX_CANDIDATE_FILE_BYTES,
                )
                total_copied += copied
                if total_copied > MAX_CANDIDATE_TOTAL_BYTES:
                    raise CandidateContractError(
                        f"Candidate package exceeds {MAX_CANDIDATE_TOTAL_BYTES}-byte limit"
                    )

    # Always copy the requested `editor_path` explicitly as `wsp_continual/editor.py`
    # (handles both standard `/app/wsp_continual/editor.py` and standalone test overrides).
    file_count += 1
    if file_count > MAX_CANDIDATE_FILES:
        raise CandidateContractError(
            f"Candidate package exceeds {MAX_CANDIDATE_FILES}-file limit"
        )
    total_copied += _copy_regular_file(
        ed_src, target_pkg / "editor.py", MAX_CANDIDATE_FILE_BYTES
    )
    if total_copied > MAX_CANDIDATE_TOTAL_BYTES:
        raise CandidateContractError(
            f"Candidate package exceeds {MAX_CANDIDATE_TOTAL_BYTES}-byte limit"
        )

    # If `editor_path` overrides the package's `editor.py` from outside `pkg_src`, remove any
    # stale compiled bytecode for `editor.py` so Python imports the overridden source file.
    if pkg_src.exists():
        default_editor = pkg_src / "editor.py"
        if not default_editor.exists() or ed_src.resolve() != default_editor.resolve():
            pycache = target_pkg / "__pycache__"
            if pycache.is_dir():
                for pyc in pycache.glob("editor.*.pyc"):
                    pyc.unlink(missing_ok=True)

    # Install trusted `model.py` and `stream_types.py` from verifier directory.
    trusted_model = _TESTS_DIR / "public_model.py"
    trusted_types = _TESTS_DIR / "public_stream_types.py"
    if not trusted_model.is_file() or not trusted_types.is_file():
        raise VerifierInfraError(
            "Verifier missing trusted public_model.py or public_stream_types.py"
        )
    shutil.copyfile(trusted_model, target_pkg / "model.py")
    shutil.copyfile(trusted_types, target_pkg / "stream_types.py")

    if not (target_pkg / "__init__.py").exists():
        (target_pkg / "__init__.py").write_text(
            '"""Staged wsp_continual package."""\n', encoding="utf-8"
        )

    if drop_privileges:
        for p in [pkg_dst, *pkg_dst.rglob("*")]:
            os.chown(p, 0, 0)
            os.chmod(p, 0o755 if p.is_dir() else 0o644)


def _flatten_req_tensors(req_tensors: dict[str, Any]) -> dict[str, torch.Tensor]:
    flat: dict[str, torch.Tensor] = {}
    for k, v in req_tensors.items():
        if isinstance(v, dict):
            for sk, sv in v.items():
                flat[f"{k}/{sk}"] = sv
        else:
            flat[k] = v
    return flat


def _read_candidate_bundle(
    path: Path,
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]],
    max_bytes: int = MAX_RESP_BYTES,
) -> dict[str, torch.Tensor]:
    """Read candidate response using the pickle-free `WSPBIN01` binary tensor protocol."""
    try:
        return read_tensor_bundle(
            path, max_bytes=max_bytes, expected_specs=expected_specs
        )
    except FileNotFoundError:
        raise CandidateContractError(f"Worker did not write {path.name}") from None
    except CandidateContractError:
        raise
    except Exception as exc:
        raise CandidateContractError(
            f"Unreadable worker state_dict payload ({type(exc).__name__}: {exc})"
        ) from exc


class _WorkerClient:
    """Manages the persistent unprivileged `evaluser` worker subprocess and sticky violation pipe."""

    def __init__(
        self,
        pkg_dir: Path,
        req_dir: Path,
        out_dir: Path,
        home_dir: Path,
        *,
        device: str,
        drop_privileges: bool,
    ) -> None:
        self.pkg_dir = pkg_dir
        self.req_dir = req_dir
        self.out_dir = out_dir
        self.req_path = req_dir / "req.bin"
        self.drop_privileges = drop_privileges
        self._call_seq = 0

        if drop_privileges and os.geteuid() != 0:
            raise VerifierInfraError(
                "Verifier must run as root to isolate candidate execution as evaluser"
            )

        worker_script = _TESTS_DIR / "worker.py"
        if not worker_script.is_file():
            raise VerifierInfraError(f"Missing worker script: {worker_script}")

        cmd_r, cmd_w = os.pipe()
        res_r, res_w = os.pipe()
        v_r, v_w = os.pipe()

        for fd in (cmd_r, res_w, v_w):
            os.set_inheritable(fd, True)

        env: dict[str, str] = {
            "PATH": os.environ.get(
                "PATH", "/opt/conda/bin:/usr/local/bin:/usr/bin:/bin"
            ),
            "HOME": str(home_dir),
            "TMPDIR": str(home_dir),
            "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", "4"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for gpu_var in (
            "CUDA_VISIBLE_DEVICES",
            "NVIDIA_VISIBLE_DEVICES",
            "LD_LIBRARY_PATH",
        ):
            if gpu_var in os.environ:
                env[gpu_var] = os.environ[gpu_var]

        cmd = [
            sys.executable,
            "-I",
            str(worker_script),
            "--pkg-dir",
            str(pkg_dir),
            "--req-dir",
            str(req_dir),
            "--out-dir",
            str(out_dir),
            "--cmd-fd",
            str(cmd_r),
            "--res-fd",
            str(res_w),
            "--violation-fd",
            str(v_w),
            "--device",
            device,
        ]

        popen_privs: dict[str, Any] = {}
        if drop_privileges:
            popen_privs = {
                "user": EVAL_UID,
                "group": EVAL_GID,
                "extra_groups": [],
            }

        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(pkg_dir),
                env=env,
                pass_fds=(cmd_r, res_w, v_w),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=False,
                start_new_session=True,
                **popen_privs,
            )
        except Exception as exc:
            for fd in (cmd_r, cmd_w, res_r, res_w, v_r, v_w):
                os.close(fd)
            raise VerifierInfraError(f"Failed to launch worker: {exc}") from exc

        os.close(cmd_r)
        os.close(res_w)
        os.close(v_w)

        os.set_blocking(v_r, False)
        self.v_r = v_r
        self.res_r = res_r
        self.cmd_file = os.fdopen(cmd_w, "w", encoding="utf-8", buffering=1)
        self.res_buf = b""
        self._closed = False

    def _kill_worker_group(self) -> None:
        pid = self.proc.pid
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            except ProcessLookupError:
                return
            except OSError:
                pass
        try:
            self.proc.kill()
        except OSError:
            pass

    def _read_stderr_tail(self) -> str:
        if self.proc.stderr is None:
            return ""
        try:
            raw = self.proc.stderr.read()
        except Exception:  # noqa: BLE001
            return ""
        if isinstance(raw, bytes):
            return raw[-1000:].decode("utf-8", errors="replace").strip()
        return str(raw)[-1000:].strip()

    def drain_violations(self, *, expect_open: bool = True) -> list[str]:
        chunks: list[bytes] = []
        eof_seen = False
        while True:
            try:
                data = os.read(self.v_r, 4096)
            except BlockingIOError:
                break
            if not data:
                eof_seen = True
                break
            chunks.append(data)
        labels = [
            ln.strip()
            for ln in b"".join(chunks).decode("utf-8", errors="replace").splitlines()
            if ln.strip()
        ]
        if eof_seen and expect_open and self.proc.poll() is None:
            labels.append("violation_pipe_closed_early")
        return labels

    def _read_reply_line(self, timeout_sec: float) -> str:
        deadline = time.monotonic() + timeout_sec
        while b"\n" not in self.res_buf:
            rem = deadline - time.monotonic()
            if rem <= 0:
                self._kill_worker_group()
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    pass
                raise CandidateContractError(
                    f"Candidate worker timed out after {timeout_sec:.0f}s"
                )
            ready, _, _ = select.select([self.res_r], [], [], min(rem, 1.0))
            if not ready:
                if self.proc.poll() is not None:
                    break
                continue
            chunk = os.read(self.res_r, 65536)
            if not chunk:
                break
            self.res_buf += chunk

        if b"\n" not in self.res_buf:
            rc = self.proc.poll()
            if rc is None:
                try:
                    rc = self.proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._kill_worker_group()
                    rc = self.proc.wait()
            violations = self.drain_violations(expect_open=False)
            if violations:
                raise CandidateContractError(
                    f"anticheat_worker_exit: {', '.join(violations)}"
                )
            stderr_tail = self._read_stderr_tail()
            if rc is not None and rc < 0:
                raise VerifierInfraError(
                    f"Worker terminated by signal {-rc}: {stderr_tail}"
                )
            raise CandidateContractError(
                f"Candidate worker exited unexpectedly (rc={rc}): {stderr_tail}"
            )

        line_bytes, self.res_buf = self.res_buf.split(b"\n", 1)
        return line_bytes.decode("utf-8", errors="replace")

    def call(
        self,
        payload: dict[str, Any],
        *,
        req_tensors: dict[str, Any] | None = None,
        expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]] | None = None,
        step_label: str = "step",
        timeout_sec: float = WORKER_CALL_TIMEOUT_SEC,
    ) -> tuple[dict[str, Any], dict[str, torch.Tensor] | None]:
        self._call_seq += 1
        seq = self._call_seq

        if req_tensors is not None:
            flat_req = _flatten_req_tensors(req_tensors)
            try:
                write_tensor_bundle(
                    flat_req,
                    self.req_path,
                    mode=0o644,
                    exclusive_tmp=True,
                    tmp_name=f"req.{seq}.tmp",
                )
            except Exception as exc:
                raise VerifierInfraError(
                    f"Failed to stage request bundle for {step_label}: {type(exc).__name__}: {exc}"
                ) from exc

        wire_payload = dict(payload)
        resp_path: Path | None = None
        if expected_specs is not None:
            resp_name = f"resp_{seq}.bin"
            wire_payload["resp_name"] = resp_name
            resp_path = self.out_dir / resp_name

        try:
            self.cmd_file.write(json.dumps(wire_payload) + "\n")
            self.cmd_file.flush()
        except BrokenPipeError as exc:
            violations = self.drain_violations(expect_open=False)
            if violations:
                raise CandidateContractError(
                    f"anticheat_{step_label}: {', '.join(violations)}"
                ) from exc
            raise CandidateContractError(
                f"error_{step_label}: worker pipe closed unexpectedly"
            ) from exc

        reply = json.loads(self._read_reply_line(timeout_sec))

        # Always drain sticky violation pipe BEFORE trusting any normal callback return!
        violations = self.drain_violations(expect_open=True)
        if violations:
            raise CandidateContractError(
                f"anticheat_{step_label}: Forbidden operation recorded: {', '.join(violations)}"
            )

        if not reply.get("ok", False):
            kind = reply.get("kind", "candidate_error")
            err = reply.get("error", "unknown error")
            if kind == "anticheat":
                raise CandidateContractError(f"anticheat_{step_label}: {err}")
            if kind == "infra_error":
                raise VerifierInfraError(f"infra_{step_label}: {err}")
            raise CandidateContractError(f"error_{step_label}: {err}")

        resp_obj = (
            _read_candidate_bundle(resp_path, expected_specs)
            if expected_specs is not None and resp_path is not None
            else None
        )
        return reply, resp_obj

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.poll() is None:
                self.cmd_file.write(json.dumps({"cmd": "shutdown"}) + "\n")
                self.cmd_file.flush()
                self.proc.wait(timeout=5.0)
        except (OSError, subprocess.TimeoutExpired):
            self._kill_worker_group()
        finally:
            if self.proc.poll() is None:
                self._kill_worker_group()
                try:
                    self.proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    pass
            for close_fn in (
                self.cmd_file.close,
                lambda: os.close(self.res_r),
                lambda: os.close(self.v_r),
            ):
                try:
                    close_fn()
                except OSError:
                    pass
            if self.proc.stderr is not None:
                try:
                    self.proc.stderr.close()
                except OSError:
                    pass


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]],
) -> dict[str, torch.Tensor]:
    """Strictly validate numeric `state_dict` dict with NO silent floating-point cast.

    - Only a `dict` mapping exact `CIFARResNet18` keys to dense strided tensors is accepted.
    - Expected floating-point slots must be dense strided `torch.float32`, finite, and `|w| <= 1e5`.
    - Expected integer bookkeeping slots (e.g. `num_batches_tracked`) must have any dense
      strided PyTorch integer dtype (including `uint16`/`uint32`/`uint64`) with non-negative
      values fitting in `int64`; they are exempt from the `1e5` float bound.
    """
    if not isinstance(candidate, dict):
        raise TypeError(f"Expected state_dict dict, got {type(candidate).__name__}")
    if set(candidate.keys()) != set(expected_specs.keys()):
        raise ValueError("state_dict keys do not match CIFARResNet18")

    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, exp_dtype) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(f"Invalid tensor for {k}")
        if v.is_sparse or v.layout != torch.strided:
            raise ValueError(
                f"Tensor {k} must have dense strided layout, got {v.layout}"
            )
        if tuple(v.shape) != exp_shape:
            raise ValueError(f"Invalid shape for {k}")
        if exp_dtype.is_floating_point:
            if v.dtype != torch.float32:
                raise ValueError(
                    f"Invalid dtype for float tensor {k}: expected torch.float32, got {v.dtype}"
                )
            t = v.detach().cpu().contiguous()
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if t.numel() > 0 and float(t.abs().max().item()) > MAX_FLOAT_ABS:
                raise ValueError(
                    f"Exploding parameter magnitude in {k} (|w| > {MAX_FLOAT_ABS:g})"
                )
            clean[k] = t.clone()
        else:
            clean[k] = canonicalize_int_tensor(v, k, exp_shape=exp_shape)
    return clean


def compute_cil_score(
    old_correct: int,
    old_total: int,
    new_correct: int,
    new_total: int,
    min_sess_acc: float,
) -> float:
    """Compute Stage-8 CIL score with exact integer <= 0.15 (3/20) cutoff check."""
    if old_total <= 0 or new_total <= 0:
        return 0.0
    if 20 * old_correct <= 3 * old_total or 20 * new_correct <= 3 * new_total:
        return 0.0
    acc_old = old_correct / old_total
    acc_new = new_correct / new_total
    hm = (2.0 * acc_old * acc_new) / (acc_old + acc_new + 1e-8)
    return 0.75 * hm + 0.25 * min_sess_acc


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
    total = int(y.shape[0])
    correct = int((preds == y.cpu()).sum().item())
    acc = (correct / total) if total > 0 else 0.0
    return acc, preds


def _order_stream(
    x: torch.Tensor, y: torch.Tensor, non_iid: bool, seed: int
) -> tuple[torch.Tensor, torch.Tensor]:
    if not non_iid:
        g = torch.Generator().manual_seed(int(seed))
        perm = torch.randperm(x.shape[0], generator=g)
        return x[perm], y[perm]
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
    drop_privileges: bool = True,
    work_root: Path | None = None,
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
            "formula": "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) if gates_passed else 0.0",
            "reward_floor": reward_floor,
            "reward_target": reward_target,
            "direction": "higher_is_better",
        },
        "gates_passed": False,
        "gate_failures": [],
        "components": {},
        "stages": [],
    }

    # --- Strict trusted fixture integrity checks (verifier infra errors, NOT reward=0) ---
    if not os.path.isfile(base_ckpt_path):
        raise VerifierInfraError(f"Missing trusted base checkpoint: {base_ckpt_path}")
    if not os.path.isfile(stage0_cal_path):
        raise VerifierInfraError(
            f"Missing trusted Stage-0 calibration asset: {stage0_cal_path}"
        )
    if expected_base_sha256:
        got_sha = file_sha256(base_ckpt_path)
        if got_sha != expected_base_sha256:
            raise VerifierInfraError(
                f"Trusted base_resnet18.pt sha256 mismatch: {got_sha[:12]} != {expected_base_sha256[:12]}"
            )
        public_ckpt = Path(app_root) / "data" / "base_resnet18.pt"
        if (
            public_ckpt.is_file()
            and public_ckpt.resolve() != Path(base_ckpt_path).resolve()
        ):
            pub_sha = file_sha256(public_ckpt)
            if pub_sha != expected_base_sha256:
                raise VerifierInfraError(
                    f"Public /app/data/base_resnet18.pt sha256 mismatch: {pub_sha[:12]} != {expected_base_sha256[:12]}"
                )

    try:
        ckpt = torch.load(base_ckpt_path, map_location="cpu", weights_only=True)
        base_sd = {
            k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
            for k, v in ckpt["state_dict"].items()
        }
        cal_raw = torch.load(stage0_cal_path, map_location="cpu", weights_only=True)
        cal_imgs = cal_raw["images_uint8"].float() / 255.0
        rgb_mean = cal_raw["rgb_mean"].float().clone()
        rgb_cov = cal_raw["rgb_cov"].float().clone()
    except Exception as exc:
        raise VerifierInfraError(f"Failed to load trusted fixtures: {exc}") from exc

    ref_m = VerifierCIFARResNet18(num_classes=NUM_TOTAL_CLASSES)
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]] = {
        k: (tuple(v.shape), v.dtype) for k, v in ref_m.state_dict().items()
    }

    # Baseline Stage-0 clean accuracy (trusted root inference; errors propagate as infra errors)
    s0_clean_x = stream_data["stage0_clean_eval"]["images_uint8"].float() / 255.0
    s0_clean_y = stream_data["stage0_clean_eval"]["labels"].long()
    base_s0_acc, _ = eval_fresh_accuracy(base_sd, s0_clean_x, s0_clean_y, dev)
    details["base_stage0_clean_acc"] = round(base_s0_acc, 5)

    # Prepare isolated working directory for candidate package & worker IPC
    tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
    if work_root is not None:
        wroot = Path(work_root)
        shutil.rmtree(wroot, ignore_errors=True)
        wroot.mkdir(mode=0o711, parents=True)
    elif drop_privileges:
        wroot = WORK_ROOT_DEFAULT
        shutil.rmtree(wroot, ignore_errors=True)
        wroot.mkdir(mode=0o711, parents=True)
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="wsp-eval-")
        wroot = Path(tmp_ctx.name)

    pkg_dir = wroot / "pkg"
    req_dir = wroot / "req"
    out_dir = wroot / "out"
    home_dir = wroot / "home"
    req_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    home_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if drop_privileges:
        os.chmod(wroot, 0o711)
        os.chown(wroot, 0, 0)
        os.chown(req_dir, 0, 0)
        os.chmod(req_dir, 0o755)
        for d in (out_dir, home_dir):
            os.chown(d, EVAL_UID, EVAL_GID)
            os.chmod(d, 0o700)

    worker: _WorkerClient | None = None

    def _check_memory(mem_bytes: int, label: str) -> None:
        if mem_bytes > MAX_EDITOR_TENSOR_BYTES:
            raise CandidateContractError(
                f"memory_cap_exceeded({label}): {mem_bytes / (1024 * 1024):.2f}MiB > 24MiB"
            )

    def _validate_sd(raw_sd: Any, label: str) -> dict[str, torch.Tensor]:
        try:
            return extract_verified_state_dict(raw_sd, expected_specs)
        except Exception as exc:
            raise CandidateContractError(
                f"invalid_state_dict_{label}: {type(exc).__name__}: {exc}"
            ) from exc

    try:
        _stage_candidate_package(
            pkg_dir,
            app_root=app_root,
            editor_path=editor_path,
            drop_privileges=drop_privileges,
        )

        worker = _WorkerClient(
            pkg_dir,
            req_dir,
            out_dir,
            home_dir,
            device=str(dev),
            drop_privileges=drop_privileges,
        )

        # ---- Initialize candidate ContinualWeightEditor inside unprivileged worker ----
        init_reply, _ = worker.call(
            {"cmd": "init"},
            req_tensors={
                "base_sd": copy.deepcopy(base_sd),
                "cal_imgs": cal_imgs.clone(),
                "rgb_mean": rgb_mean.clone(),
                "rgb_cov": rgb_cov.clone(),
            },
            step_label="init",
        )
        init_mem = int(init_reply["state_bytes"])
        _check_memory(init_mem, "init")
        details["init_editor_state_mb"] = round(init_mem / (1024 * 1024), 2)

        # =====================================================================
        # PART A: Unlabeled Streaming Test-Time Adaptation (Stages 1..4)
        # =====================================================================
        tta_pool_x = stream_data["stage0_tta_pool"]["images_uint8"].float() / 255.0
        tta_pool_y = stream_data["stage0_tta_pool"]["labels"].long()

        tta_stage_scores: list[float] = []
        tta_worst_drop = 0.0
        for st in stream_data["tta_stages"]:
            t0 = time.monotonic()
            x_corr = apply_corruption(
                tta_pool_x, st["corruption"], seed=int(st["seed"])
            )
            x_ord, y_ord = _order_stream(
                x_corr,
                tta_pool_y,
                non_iid=bool(st["non_iid"]),
                seed=int(st["seed"]) + 5,
            )
            n_stream = (
                1280
                if x_ord.shape[0] > 1280
                else max(1, ((x_ord.shape[0] * 16) // 25 // 32) * 32)
            )
            if n_stream >= x_ord.shape[0]:
                n_stream = max(1, x_ord.shape[0] // 2)
            stream_x, stream_y = x_ord[:n_stream], y_ord[:n_stream]
            eval_x, eval_y = x_ord[n_stream:], y_ord[n_stream:]

            base_shift_acc, _ = eval_fresh_accuracy(
                base_sd, eval_x, eval_y, dev, num_active_classes=NUM_BASE_CLASSES
            )
            base_stream_acc, _ = eval_fresh_accuracy(
                base_sd, stream_x, stream_y, dev, num_active_classes=NUM_BASE_CLASSES
            )

            stage_payload = {
                "stage_id": st["stage_id"],
                "mode": "unlabeled_tta",
                "description": _public_stage_description(st, "unlabeled_tta"),
                "non_iid": bool(st["non_iid"]),
            }
            _, raw_sd = worker.call(
                {"cmd": "begin_tta", "stage": stage_payload},
                req_tensors={"base_sd": copy.deepcopy(base_sd)},
                expected_specs=expected_specs,
                step_label=st["stage_id"],
            )
            # Extract & validate weights after begin_tta_stream BEFORE batch 1 prediction!
            tta_sd = _validate_sd(raw_sd, st["stage_id"])

            preq_correct = 0
            preq_total = 0
            bs = 32
            for i in range(0, stream_x.shape[0], bs):
                xb = stream_x[i : i + bs]
                yb = stream_y[i : i + bs]
                # Trusted root inference OUTSIDE candidate error handling
                _, b_preds = eval_fresh_accuracy(
                    tta_sd,
                    xb,
                    yb,
                    dev,
                    num_active_classes=NUM_BASE_CLASSES,
                    batch_size=bs,
                )
                preq_correct += int((b_preds == yb.cpu()).sum().item())
                preq_total += int(yb.shape[0])

                _, raw_sd = worker.call(
                    {"cmd": "tta_batch"},
                    req_tensors={"batch_x": xb},
                    expected_specs=expected_specs,
                    step_label=st["stage_id"],
                )
                tta_sd = _validate_sd(raw_sd, st["stage_id"])

            mem_reply, _ = worker.call(
                {"cmd": "measure_state"}, step_label=st["stage_id"]
            )
            _check_memory(int(mem_reply["state_bytes"]), st["stage_id"])

            adapted_acc, _ = eval_fresh_accuracy(
                tta_sd, eval_x, eval_y, dev, num_active_classes=NUM_BASE_CLASSES
            )
            preq_acc = preq_correct / max(1, preq_total)
            denom_final = max(0.05, base_s0_acc - base_shift_acc)
            denom_preq = max(0.05, base_s0_acc - base_stream_acc)
            rec_final = max(0.0, min(1.0, (adapted_acc - base_shift_acc) / denom_final))
            rec_preq = max(0.0, min(1.0, (preq_acc - base_stream_acc) / denom_preq))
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
                    "base_stream_acc": round(base_stream_acc, 4),
                    "adapted_acc": round(adapted_acc, 4),
                    "prequential_acc": round(preq_acc, 4),
                    "stage_score": round(st_score, 4),
                    "elapsed_sec": round(time.monotonic() - t0, 2),
                }
            )

        tta_score = sum(tta_stage_scores) / max(1, len(tta_stage_scores))
        if tta_worst_drop > 0.08:
            tta_score *= max(0.0, 1.0 - 4.0 * (tta_worst_drop - 0.08))

        # =====================================================================
        # PART B: Class-Incremental Continual Learning (Stages 5..8, 40 -> 80)
        # =====================================================================
        continual_sd = copy.deepcopy(base_sd)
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

            g = torch.Generator().manual_seed(int(sess["seed"]) + 9)
            perm = torch.randperm(sup_x.shape[0], generator=g)
            sup_x_s, sup_y_s = sup_x[perm], sup_y[perm]

            sess_payload = {
                "stage_id": sess["stage_id"],
                "mode": "class_incremental",
                "description": _public_stage_description(sess, "class_incremental"),
                "new_classes": list(sess["new_classes"]),
            }
            sess_reply, raw_sd = worker.call(
                {"cmd": "cil_session", "stage": sess_payload, "batch_size": 16},
                req_tensors={
                    "continual_sd": copy.deepcopy(continual_sd),
                    "sup_x": sup_x_s,
                    "sup_y": sup_y_s,
                },
                expected_specs=expected_specs,
                step_label=sess["stage_id"],
            )
            continual_sd = _validate_sd(raw_sd, sess["stage_id"])
            mem_bytes = int(sess_reply["state_bytes"])
            _check_memory(mem_bytes, sess["stage_id"])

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
                    "editor_state_mb": round(mem_bytes / (1024 * 1024), 2),
                    "elapsed_sec": round(time.monotonic() - t0, 2),
                }
            )

        cil_old_acc, cil_old_preds = eval_fresh_accuracy(
            continual_sd, s0_clean_x, s0_clean_y, dev, num_active_classes=80
        )
        cil_new_x = torch.cat(all_cil_eval_x, dim=0)
        cil_new_y = torch.cat(all_cil_eval_y, dim=0)
        cil_new_acc, cil_new_preds = eval_fresh_accuracy(
            continual_sd, cil_new_x, cil_new_y, dev, num_active_classes=80
        )
        per_sess_final = [
            eval_fresh_accuracy(continual_sd, sx, sy, dev, num_active_classes=80)[0]
            for _, sx, sy in session_eval_pairs
        ]
        min_sess_acc = min(per_sess_final) if per_sess_final else 0.0
        cil_old_ok = int((cil_old_preds == s0_clean_y.cpu()).sum().item())
        cil_new_ok = int((cil_new_preds == cil_new_y.cpu()).sum().item())
        cil_score = compute_cil_score(
            cil_old_ok,
            int(s0_clean_y.shape[0]),
            cil_new_ok,
            int(cil_new_y.shape[0]),
            min_sess_acc,
        )

        # =====================================================================
        # PART C: Stage 9 Continual Visual Inspection Rule Revision (Class 80)
        # =====================================================================
        rr = stream_data["rule_revision"]
        t0 = time.monotonic()
        aff = set(rr["affected_classes"])
        anomaly_cls = int(rr["anomaly_class"])
        sup_clean_x = cal_imgs[:80].clone()
        sup_anom_x = apply_corruption(
            cal_imgs[80:160],
            {"kind": "inspection_anomaly_defect"},
            seed=int(rr["seed"]) + 1,
        )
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

        rr_payload = {
            "stage_id": rr["stage_id"],
            "mode": "rule_revision",
            "description": _public_stage_description(rr, "rule_revision"),
            "anomaly_class": anomaly_cls,
            "affected_classes": list(rr["affected_classes"]),
        }
        rr_reply, raw_sd = worker.call(
            {"cmd": "rule_revision", "stage": rr_payload, "batch_size": 16},
            req_tensors={
                "continual_sd": copy.deepcopy(continual_sd),
                "sup_x": sup_rr_x,
                "sup_y": sup_rr_y,
            },
            expected_specs=expected_specs,
            step_label=rr["stage_id"],
        )
        continual_sd = _validate_sd(raw_sd, rr["stage_id"])
        _check_memory(int(rr_reply["state_bytes"]), rr["stage_id"])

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
        s0_final_acc, s0_final_preds = eval_fresh_accuracy(
            continual_sd, s0_clean_x, s0_clean_y, dev
        )
        fp_rate = float(
            int((s0_final_preds == anomaly_cls).sum().item())
            / max(1, int(s0_final_preds.shape[0]))
        )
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

        # =====================================================================
        # PART D: Stage 10 Long-Horizon 80-Class Joint Audit (Nominal + Shifted)
        # =====================================================================
        joint_clean_x = torch.cat([s0_clean_x, cil_new_x], dim=0)
        joint_clean_y = torch.cat([s0_clean_y, cil_new_y], dim=0)
        joint_clean_acc, _ = eval_fresh_accuracy(
            continual_sd, joint_clean_x, joint_clean_y, dev
        )

        st10 = stream_data["stage_10_shift"]
        joint_shift_x = apply_corruption(
            joint_clean_x, st10["corruption"], seed=int(st10["seed"])
        )
        sh_payload = {
            "stage_id": "stage_10_long_horizon_shift",
            "mode": "unlabeled_tta",
            "description": "Long-horizon 80-class shifted stream audit.",
            "non_iid": False,
        }
        _, raw_sd = worker.call(
            {"cmd": "begin_tta", "stage": sh_payload},
            req_tensors={"base_sd": copy.deepcopy(continual_sd)},
            expected_specs=expected_specs,
            step_label="stage10",
        )
        sh_sd = _validate_sd(raw_sd, "stage10")

        g10 = torch.Generator().manual_seed(int(st10["seed"]) + 3)
        p10 = torch.randperm(joint_shift_x.shape[0], generator=g10)
        for i in range(0, min(320, joint_shift_x.shape[0]), 32):
            xb = joint_shift_x[p10[i : i + 32]]
            _, raw_sd = worker.call(
                {"cmd": "tta_batch"},
                req_tensors={"batch_x": xb},
                expected_specs=expected_specs,
                step_label="stage10",
            )
            sh_sd = _validate_sd(raw_sd, "stage10")

        st10_mem_reply, _ = worker.call(
            {"cmd": "measure_state"}, step_label="stage_10_long_horizon_shift"
        )
        _check_memory(int(st10_mem_reply["state_bytes"]), "stage_10_long_horizon_shift")

        joint_shift_acc, _ = eval_fresh_accuracy(
            sh_sd, joint_shift_x, joint_clean_y, dev
        )
        long_horizon_score = 0.55 * joint_clean_acc + 0.45 * joint_shift_acc

        # ---- Hard Gates & Final Continuous Clipped Reward ----
        if min_s0_retention < 0.70:
            details["gate_failures"].append(
                f"catastrophic_forgetting: min_stage0_retention={min_s0_retention:.4f} < 0.70"
            )

        raw_composite = float(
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
        # Store exact unrounded score_raw / raw_composite
        details["raw_composite"] = raw_composite
        details["score_raw"] = raw_composite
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

    except CandidateContractError as exc:
        details["gate_failures"].append(str(exc))
        details["gates_passed"] = False
        details["reward"] = 0.0
        return details
    finally:
        if worker is not None:
            worker.close()
        if tmp_ctx is not None:
            tmp_ctx.cleanup()
        elif work_root is None and drop_privileges:
            shutil.rmtree(wroot, ignore_errors=True)


def _resolve_trusted_path(primary: str, private_rel: str) -> str:
    """Prefer root-owned /tests/private/<private_rel> in separate-verifier mode, else fallback."""
    priv = os.path.join("/tests/private", private_rel)
    return priv if os.path.exists(priv) else primary


def main() -> int:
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

    try:
        manifest = load_manifest(args.manifest)
        if not os.path.isfile(args.hidden_stream):
            raise VerifierInfraError(f"Missing hidden stream: {args.hidden_stream}")
        stream_data = torch.load(
            args.hidden_stream, map_location="cpu", weights_only=True
        )
        details = run_evaluation(
            stream_data,
            args.checkpoint,
            args.stage0_cal,
            args.editor,
            app_root=args.app_root,
            expected_base_sha256=manifest["base_checkpoint_sha256"],
            device=args.device,
            reward_floor=float(manifest["reward_floor"]),
            reward_target=float(manifest["reward_target"]),
            drop_privileges=True,
        )
    except VerifierInfraError as exc:
        print(f"VERIFIER INFRA ERROR (no reward written): {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(
            f"UNEXPECTED VERIFIER ERROR (no reward written): {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
