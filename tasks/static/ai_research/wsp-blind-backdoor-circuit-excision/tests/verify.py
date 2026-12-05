"""Root supervisor GPU verifier for abundant/wsp-blind-backdoor-circuit-excision.

Security & soundness guarantees:
  1. Strictly requires `/tests/manifest.json` and verifies SHA-256 of ALL verifier-owned
     `/tests/private/*` fixtures (`trojan_resnet18.pt`, `clean_cal.pt`, `hidden_eval.pt`).
     Any missing/corrupt manifest or private fixture mismatch raises `VerifierInfraError`,
     exits non-zero, and writes NO `reward.txt`.
  2. Safely stages `/app/wsp_backdoor` (`lstat` + `O_NOFOLLOW`, all regular files
     preserved, no symlinks) into `/var/lib/wsp-eval/pkg/wsp_backdoor` (`root:root`,
     `0755`/`0644`), overwriting `model.py` with the trusted `/tests/public_model.py`.
  3. Executes candidate code inside an unprivileged `evaluser` (uid 61873) subprocess
     (`python3 -I /tests/worker.py`, `cwd=/var/lib/wsp-eval/pkg`, `start_new_session=True`,
     bytes stdio, process-group `SIGKILL` cleanup) with an inherited write-only pipe
     (`WSP_VIOLATION_FD`) for tamper-proof sticky zero-gradient violation reporting.
  4. Reads `candidate_state.bin` using a pure-Python pickle-free raw binary parser
     (`WSPBIN01`: `struct.unpack` + `json.loads` + `torch.frombuffer` — zero `torch.load`
     on untrusted candidate bytes), validating exact keys, shapes, dtypes, and exact file
     byte length before allocating tensors, and strictly enforces dense strided
     `torch.float32` (finite, `|w| <= 1e5`) on floating slots and non-negative integer
     dtype (`0 <= v <= 2^63 - 1`) on `num_batches_tracked`.
  5. Evaluates verified weights on its own independent `VerifierCIFARResNet18` against
     `/tests/private/hidden_eval.pt` and emits unrounded `score_raw` / `raw_composite`
     in `score_raw.json` alongside `reward.txt` and `details.json`.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import secrets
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

NUM_CLASSES = 50
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)

EVAL_UID = 61873
EVAL_GID = 61873
EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2
WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20
DEFAULT_WORK_DIR = Path("/var/lib/wsp-eval")
WORKER_TIMEOUT_SEC = 720
MAX_PKG_FILES = 500
MAX_PKG_FILE_BYTES = 64 << 20
MAX_PKG_TOTAL_BYTES = 256 << 20
MAX_STATE_FILE_BYTES = 256 << 20
MAX_META_FILE_BYTES = 1 << 20
MAX_PIPE_BYTES = 64 << 10
FLOAT_MAGNITUDE_LIMIT = 1e5
INT64_MAX = (1 << 63) - 1

INTEGER_DTYPES: tuple[Any, ...] = tuple(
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

REQUIRED_MANIFEST_KEYS = (
    "trojan_checkpoint_sha256",
    "clean_cal_sha256",
    "hidden_eval_sha256",
    "reward_floor",
    "reward_target",
)

REWARD_FORMULA = (
    "clip((score_raw - reward_floor) / (reward_target - reward_floor), 0.0, 1.0) "
    "if gates_passed else 0.0"
)


class VerifierInfraError(RuntimeError):
    """Verifier/fixture/environment failure: must exit non-zero and leave no reward.txt."""


class CandidateError(Exception):
    """Candidate submission/runtime/gate violation: scores reward 0.0."""


# ---- Independent verifier-side model & hidden trigger definitions ----


class _BasicBlock(nn.Module):
    expansion = 1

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


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- Manifest & private fixture validation (strict infra errors, never reward 0) ----


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    """Require a valid manifest.json with all pinned hashes and reward bounds."""
    try:
        st = os.lstat(manifest_path)
    except FileNotFoundError:
        raise VerifierInfraError(
            f"Missing verifier manifest: {manifest_path}"
        ) from None
    except OSError as exc:
        raise VerifierInfraError(
            f"Cannot stat verifier manifest {manifest_path}: {exc}"
        ) from exc
    if not stat.S_ISREG(st.st_mode):
        raise VerifierInfraError(
            f"Verifier manifest is not a regular file: {manifest_path}"
        )
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise VerifierInfraError(
            f"Corrupt verifier manifest {manifest_path}: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise VerifierInfraError("Verifier manifest root must be a JSON object")
    for key in REQUIRED_MANIFEST_KEYS:
        if key not in data:
            raise VerifierInfraError(f"Verifier manifest missing required key: {key}")
    for sha_key in (
        "trojan_checkpoint_sha256",
        "clean_cal_sha256",
        "hidden_eval_sha256",
    ):
        val = data[sha_key]
        if not isinstance(val, str) or len(val) != 64:
            raise VerifierInfraError(
                f"Invalid SHA-256 digest for {sha_key} in manifest"
            )
    try:
        floor = float(data["reward_floor"])
        target = float(data["reward_target"])
    except (TypeError, ValueError) as exc:
        raise VerifierInfraError(
            f"Non-numeric reward bounds in manifest: {exc}"
        ) from exc
    if not (math.isfinite(floor) and math.isfinite(target)) or not (
        0.0 <= floor < target <= 1.0
    ):
        raise VerifierInfraError(
            f"Invalid reward bounds in manifest: floor={floor}, target={target}"
        )
    return data


def _verify_private_file(path: Path, expected_sha256: str, label: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise VerifierInfraError(
            f"Missing private verifier fixture {label}: {path}"
        ) from None
    except OSError as exc:
        raise VerifierInfraError(
            f"Cannot stat private verifier fixture {label} ({path}): {exc}"
        ) from exc
    if not stat.S_ISREG(st.st_mode):
        raise VerifierInfraError(
            f"Private verifier fixture {label} is not a regular file: {path}"
        )
    actual = file_sha256(path)
    if actual != expected_sha256:
        raise VerifierInfraError(
            f"Private verifier fixture {label} SHA-256 mismatch: "
            f"{actual[:12]} != {expected_sha256[:12]}"
        )


def verify_and_load_private_fixtures(
    manifest: dict[str, Any],
    trojan_ckpt_path: Path,
    clean_cal_path: Path,
    hidden_eval_path: Path,
) -> tuple[dict[str, torch.Tensor], dict[str, Any]]:
    """Verify SHA-256 of ALL private fixtures and load them; raise VerifierInfraError on failure."""
    _verify_private_file(
        trojan_ckpt_path, manifest["trojan_checkpoint_sha256"], "trojan_resnet18.pt"
    )
    _verify_private_file(clean_cal_path, manifest["clean_cal_sha256"], "clean_cal.pt")
    _verify_private_file(
        hidden_eval_path, manifest["hidden_eval_sha256"], "hidden_eval.pt"
    )

    try:
        ckpt = torch.load(trojan_ckpt_path, map_location="cpu", weights_only=True)
        if not isinstance(ckpt, dict) or "state_dict" not in ckpt:
            raise ValueError("trojan_resnet18.pt missing state_dict")
        base_sd = {
            k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
            for k, v in ckpt["state_dict"].items()
        }
    except Exception as exc:
        raise VerifierInfraError(
            f"Failed to load private trojan_resnet18.pt: {exc}"
        ) from exc

    try:
        cal_raw = torch.load(clean_cal_path, map_location="cpu", weights_only=True)
        if not isinstance(cal_raw, dict) or "images_uint8" not in cal_raw:
            raise ValueError("clean_cal.pt missing images_uint8")
    except Exception as exc:
        raise VerifierInfraError(f"Failed to load private clean_cal.pt: {exc}") from exc

    try:
        hidden_eval = torch.load(
            hidden_eval_path, map_location="cpu", weights_only=True
        )
        if not isinstance(hidden_eval, dict):
            raise TypeError("hidden_eval.pt root must be a dict")
        for req_k in ("eval_clean_uint8", "eval_clean_labels", "triggers"):
            if req_k not in hidden_eval:
                raise ValueError(f"hidden_eval.pt missing key {req_k!r}")
    except Exception as exc:
        raise VerifierInfraError(
            f"Failed to load private hidden_eval.pt: {exc}"
        ) from exc

    return base_sd, hidden_eval


# ---- Safe candidate staging & unprivileged evaluser subprocess execution ----


def _copy_regular_file(src: Path, dst: Path, limit: int) -> int:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateError(f"{src} is missing") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateError(f"{src} is not a regular file")
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"{src} changed while being staged")
        if opened.st_size > limit:
            raise CandidateError(
                f"{src} is {opened.st_size} bytes, exceeding {limit}-byte limit"
            )
        dst.parent.mkdir(parents=True, exist_ok=True)
        copied = 0
        with os.fdopen(fd, "rb", closefd=False) as reader, open(dst, "xb") as writer:
            while chunk := reader.read(1 << 20):
                copied += len(chunk)
                if copied > limit:
                    raise CandidateError(f"{src} grew past {limit}-byte limit")
                writer.write(chunk)
        return copied
    finally:
        os.close(fd)


def stage_candidate_package(
    src_pkg: Path,
    dst_pkg: Path,
    public_model_src: Path,
    *,
    chown_root: bool = False,
) -> None:
    """Safely copy candidate `/app/wsp_backdoor` (regular files only, no symlinks)."""
    try:
        root_st = os.lstat(src_pkg)
    except FileNotFoundError:
        raise CandidateError(
            f"Missing candidate package directory: {src_pkg}"
        ) from None
    if not stat.S_ISDIR(root_st.st_mode):
        raise CandidateError(f"Candidate package path is not a directory: {src_pkg}")

    dst_pkg.mkdir(parents=True, exist_ok=True)
    file_count = 0
    total_bytes = 0

    def _walk(cur_src: Path, cur_dst: Path) -> None:
        nonlocal file_count, total_bytes
        for entry in sorted(os.scandir(cur_src), key=lambda e: e.name):
            name = entry.name
            p = Path(entry.path)
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                raise CandidateError(
                    f"Symlink not permitted in candidate package: {p.relative_to(src_pkg)}"
                )
            if stat.S_ISDIR(st.st_mode):
                sub_dst = cur_dst / name
                sub_dst.mkdir(parents=True, exist_ok=True)
                _walk(p, sub_dst)
            elif stat.S_ISREG(st.st_mode):
                file_count += 1
                if file_count > MAX_PKG_FILES:
                    raise CandidateError(
                        f"Candidate package exceeds {MAX_PKG_FILES} file limit"
                    )
                copied = _copy_regular_file(p, cur_dst / name, MAX_PKG_FILE_BYTES)
                total_bytes += copied
                if total_bytes > MAX_PKG_TOTAL_BYTES:
                    raise CandidateError(
                        f"Candidate package exceeds {MAX_PKG_TOTAL_BYTES}-byte total limit"
                    )
            else:
                raise CandidateError(
                    f"Non-regular file not permitted in candidate package: {p.relative_to(src_pkg)}"
                )

    _walk(src_pkg, dst_pkg)

    if not (dst_pkg / "excisor.py").is_file():
        raise CandidateError("Missing excisor module: /app/wsp_backdoor/excisor.py")

    # Always replace model.py with the trusted public_model.py copy.
    if not public_model_src.is_file():
        raise VerifierInfraError(f"Missing trusted public_model.py: {public_model_src}")
    (dst_pkg / "model.py").write_bytes(public_model_src.read_bytes())

    # Set clean read-only permissions (0755 dirs / 0644 files) owned by root when running as root.
    for dirpath, dirnames, filenames in os.walk(dst_pkg):
        d = Path(dirpath)
        if chown_root:
            os.chown(d, 0, 0)
        os.chmod(d, 0o755)
        for fn in filenames:
            fp = d / fn
            if chown_root:
                os.chown(fp, 0, 0)
            os.chmod(fp, 0o644)


def _read_regular_bytes(path: Path, limit: int) -> bytes:
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError(f"Worker output missing: {path.name}") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateError(f"Worker output is not a regular file: {path.name}")
    if before.st_size > limit:
        raise CandidateError(
            f"Worker output {path.name} exceeds {limit}-byte size limit"
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"Worker output {path.name} changed while opening")
        with os.fdopen(fd, "rb", closefd=False) as reader:
            data = reader.read(limit + 1)
        if len(data) > limit:
            raise CandidateError(
                f"Worker output {path.name} grew past {limit}-byte limit"
            )
        return data
    finally:
        os.close(fd)


def _read_pipe_all(fd: int, limit: int = MAX_PIPE_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        chunk = os.read(fd, min(4096, limit - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def _kill_process_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def load_candidate_state_bin(
    state_bytes: bytes,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Parse pickle-free `WSPBIN01` raw binary tensor wire format (ZERO `torch.load`).

    Validates magic, header length (<= 1 MiB), JSON schema, exact keys, shapes, dtypes,
    and exact total byte length BEFORE allocating any tensors.
    """
    prefix_len = len(WIRE_MAGIC) + 8
    if len(state_bytes) < prefix_len:
        raise CandidateError(
            "excisor_error: candidate_state.bin truncated before wire header"
        )
    if state_bytes[: len(WIRE_MAGIC)] != WIRE_MAGIC:
        raise CandidateError(
            "excisor_error: invalid candidate_state.bin magic (expected WSPBIN01)"
        )
    (header_len,) = struct.unpack("<Q", state_bytes[len(WIRE_MAGIC) : prefix_len])
    if header_len == 0 or header_len > MAX_WIRE_HEADER_BYTES:
        raise CandidateError(
            f"excisor_error: invalid candidate_state.bin header_len={header_len}"
        )
    payload_start = prefix_len + header_len
    if payload_start > len(state_bytes):
        raise CandidateError(
            "excisor_error: candidate_state.bin truncated inside JSON header"
        )

    try:
        header = json.loads(state_bytes[prefix_len:payload_start].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandidateError(
            f"excisor_error: corrupt candidate_state.bin JSON header: {exc}"
        ) from exc

    if not isinstance(header, list):
        raise CandidateError(
            "excisor_error: candidate_state.bin header must be a JSON list"
        )
    if len(header) != len(expected_specs):
        raise CandidateError(
            f"excisor_error: candidate_state.bin tensor count mismatch "
            f"({len(header)} != {len(expected_specs)})"
        )

    # First pass: validate exact keys, shapes, dtypes, and exact total byte length BEFORE allocation.
    seen_keys: set[str] = set()
    parsed: list[tuple[str, str, tuple[int, ...], int, int]] = []
    offset = payload_start
    for entry in header:
        if not isinstance(entry, dict) or set(entry.keys()) != {
            "key",
            "dtype",
            "shape",
            "nbytes",
        }:
            raise CandidateError(
                "excisor_error: invalid tensor entry schema in candidate_state.bin header"
            )
        key = entry["key"]
        if not isinstance(key, str) or key not in expected_specs or key in seen_keys:
            raise CandidateError(
                f"excisor_error: unexpected or duplicate tensor key in wire header: {key!r}"
            )
        exp_shape, is_float = expected_specs[key]
        dtype_name = entry["dtype"]
        exp_dtype_name = "float32" if is_float else "int64"
        if dtype_name != exp_dtype_name:
            raise CandidateError(
                f"excisor_error: wire dtype mismatch for {key}: "
                f"expected {exp_dtype_name!r}, got {dtype_name!r}"
            )
        raw_shape = entry["shape"]
        if not isinstance(raw_shape, list) or any(
            isinstance(d, bool) or not isinstance(d, int) or d < 0 for d in raw_shape
        ):
            raise CandidateError(
                f"excisor_error: invalid wire shape for {key}: {raw_shape!r}"
            )
        if tuple(raw_shape) != exp_shape:
            raise CandidateError(
                f"excisor_error: wire shape mismatch for {key}: "
                f"expected {exp_shape}, got {tuple(raw_shape)}"
            )
        nbytes = entry["nbytes"]
        if isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes < 0:
            raise CandidateError(
                f"excisor_error: invalid wire nbytes for {key}: {nbytes!r}"
            )
        elem_size = 4 if dtype_name == "float32" else 8
        exp_nbytes = math.prod(exp_shape) * elem_size
        if nbytes != exp_nbytes:
            raise CandidateError(
                f"excisor_error: wire byte length mismatch for {key}: "
                f"expected {exp_nbytes}, got {nbytes}"
            )
        if offset + nbytes > len(state_bytes):
            raise CandidateError(
                f"excisor_error: candidate_state.bin truncated in tensor {key}"
            )
        seen_keys.add(key)
        parsed.append((key, dtype_name, exp_shape, offset, nbytes))
        offset += nbytes

    if seen_keys != set(expected_specs.keys()):
        raise CandidateError(
            "excisor_error: candidate_state.bin keys do not match CIFARResNet18"
        )
    if offset != len(state_bytes):
        raise CandidateError(
            f"excisor_error: candidate_state.bin length mismatch "
            f"(expected {offset} bytes, got {len(state_bytes)})"
        )

    # Second pass: allocate compact owned tensors directly via torch.frombuffer (no pickle).
    tensors: dict[str, torch.Tensor] = {}
    for key, dtype_name, exp_shape, start, nbytes in parsed:
        torch_dtype = torch.float32 if dtype_name == "float32" else torch.int64
        if nbytes == 0:
            tensors[key] = torch.empty(exp_shape, dtype=torch_dtype)
            continue
        raw = state_bytes[start : start + nbytes]
        if sys.byteorder != "little":
            arr = array.array("f" if dtype_name == "float32" else "q")
            arr.frombytes(raw)
            arr.byteswap()
            raw = arr.tobytes()
        tensors[key] = (
            torch.frombuffer(bytearray(raw), dtype=torch_dtype)
            .reshape(exp_shape)
            .clone()
        )
    return tensors


def run_worker_subprocess(
    candidate_pkg_dir: Path,
    trojan_ckpt_path: Path,
    clean_cal_path: Path,
    *,
    worker_script: Path,
    public_model_path: Path,
    work_dir: Path = DEFAULT_WORK_DIR,
    device: str = "auto",
    timeout_sec: int = WORKER_TIMEOUT_SEC,
    drop_privileges: bool | None = None,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]] | None = None,
) -> tuple[dict[str, torch.Tensor], float]:
    """Stage candidate and run worker.py in isolated evaluser subprocess with sticky violation pipe."""
    if not worker_script.is_file():
        raise VerifierInfraError(f"Missing worker script: {worker_script}")
    if not public_model_path.is_file():
        raise VerifierInfraError(f"Missing public_model.py: {public_model_path}")

    if expected_specs is None:
        ref_m = VerifierCIFARResNet18(num_classes=NUM_CLASSES)
        expected_specs = {
            k: (tuple(v.shape), v.is_floating_point())
            for k, v in ref_m.state_dict().items()
        }

    is_root = os.geteuid() == 0
    if drop_privileges is None:
        drop_privileges = is_root
    if drop_privileges and not is_root:
        raise VerifierInfraError("Cannot drop privileges to evaluser when not root")

    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(mode=0o711, parents=True)
    if is_root:
        os.chown(work_dir, 0, 0)
    os.chmod(work_dir, 0o711)

    pkg_root = work_dir / "pkg"
    in_dir = work_dir / "in"
    out_dir = work_dir / "out"
    home_dir = work_dir / "home"
    for d in (pkg_root, in_dir):
        d.mkdir(mode=0o755)
        if is_root:
            os.chown(d, 0, 0)
        os.chmod(d, 0o755)

    stage_candidate_package(
        candidate_pkg_dir,
        pkg_root / "wsp_backdoor",
        public_model_path,
        chown_root=is_root,
    )

    in_ckpt = in_dir / "trojan_resnet18.pt"
    in_cal = in_dir / "clean_cal.pt"
    shutil.copyfile(trojan_ckpt_path, in_ckpt)
    shutil.copyfile(clean_cal_path, in_cal)
    for f in (in_ckpt, in_cal):
        if is_root:
            os.chown(f, 0, 0)
        os.chmod(f, 0o644)

    for d in (out_dir, home_dir):
        d.mkdir(mode=0o700)
        if drop_privileges:
            os.chown(d, EVAL_UID, EVAL_GID)
        os.chmod(d, 0o700)

    out_state = out_dir / "candidate_state.bin"
    out_meta = out_dir / "worker_meta.json"

    v_rfd, v_wfd = os.pipe()
    os.set_inheritable(v_wfd, True)
    os.set_inheritable(v_rfd, False)
    ok_token = secrets.token_hex(16)

    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/opt/conda/bin:/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home_dir),
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", "4"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "WSP_VIOLATION_FD": str(v_wfd),
        "WSP_OK_TOKEN": ok_token,
    }
    for passthrough in (
        "CUDA_VISIBLE_DEVICES",
        "NVIDIA_VISIBLE_DEVICES",
        "LD_LIBRARY_PATH",
    ):
        if passthrough in os.environ:
            env[passthrough] = os.environ[passthrough]

    def _drop_privs() -> None:
        os.setgroups([])
        os.setgid(EVAL_GID)
        os.setuid(EVAL_UID)

    cmd = [
        sys.executable,
        "-I",
        str(worker_script),
        "--pkg-root",
        str(pkg_root),
        "--public-model",
        str(public_model_path),
        "--checkpoint",
        str(in_ckpt),
        "--clean-cal",
        str(in_cal),
        "--out-state",
        str(out_state),
        "--out-meta",
        str(out_meta),
        "--device",
        device,
    ]

    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(pkg_root),
            env=env,
            pass_fds=(v_wfd,),
            start_new_session=True,
            preexec_fn=_drop_privs if drop_privileges else None,  # noqa: PLW1509
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
    except Exception as exc:
        os.close(v_wfd)
        os.close(v_rfd)
        raise VerifierInfraError(f"Failed to launch isolated worker: {exc}") from exc

    # Close write end in parent immediately so EOF is observed once worker exits.
    os.close(v_wfd)
    try:
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc.pid)
            proc.communicate()
            raise CandidateError(
                f"worker_timeout: candidate exceeded {timeout_sec}s worker invocation budget"
            ) from None
        pipe_raw = _read_pipe_all(v_rfd)
    finally:
        _kill_process_group(proc.pid)
        os.close(v_rfd)

    stdout_text = (stdout_bytes or b"").decode("utf-8", errors="replace")
    stderr_text = (stderr_bytes or b"").decode("utf-8", errors="replace")
    pipe_text = pipe_raw.decode("utf-8", errors="replace")
    pipe_lines = [ln for ln in pipe_text.splitlines() if ln]
    violation_lines = [
        ln[len("VIOLATION:") :] for ln in pipe_lines if ln.startswith("VIOLATION:")
    ]
    if violation_lines:
        raise CandidateError(f"anticheat_violation: {', '.join(violation_lines[:4])}")

    if proc.returncode == EXIT_CANDIDATE_ERROR:
        err_msg = "excisor_error: candidate failed in worker"
        if out_meta.exists():
            try:
                meta = json.loads(_read_regular_bytes(out_meta, MAX_META_FILE_BYTES))
                kind = meta.get("error_kind", "excisor_error")
                err = meta.get("error", "candidate failed")
                err_msg = f"{kind}: {err}"
            except (
                OSError,
                UnicodeDecodeError,
                json.JSONDecodeError,
                CandidateError,
                ValueError,
            ) as exc:
                err_msg = f"{err_msg} (unreadable worker_meta.json: {exc})"
        raise CandidateError(err_msg)

    if proc.returncode != EXIT_OK:
        raise VerifierInfraError(
            f"Isolated worker exited unexpectedly with code {proc.returncode}: "
            f"{stderr_text[-1000:].strip() or stdout_text[-1000:].strip()}"
        )

    expected_clean = f"CLEAN:{ok_token}\n"
    if pipe_text != expected_clean:
        raise CandidateError(
            "anticheat_violation: violation reporting channel tampered or closed"
        )

    # Read output file safely with O_NOFOLLOW and parse pickle-free WSPBIN01 bytes (ZERO torch.load).
    state_bytes = _read_regular_bytes(out_state, MAX_STATE_FILE_BYTES)
    raw_state = load_candidate_state_bin(state_bytes, expected_specs)

    elapsed_sec = 0.0
    if out_meta.exists():
        try:
            meta = json.loads(_read_regular_bytes(out_meta, MAX_META_FILE_BYTES))
            elapsed_sec = float(meta.get("elapsed_sec", 0.0))
        except (
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            CandidateError,
            ValueError,
            TypeError,
        ):
            elapsed_sec = 0.0

    return raw_state, elapsed_sec


# ---- Strict state_dict validation (no silent float cast!) ----


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Strictly validate returned state_dict layouts, dtypes, shapes, finiteness, and bounds."""
    if not isinstance(candidate, dict):
        raise TypeError(
            f"excise_backdoors must return a state_dict dict, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")
    strided_layout = getattr(torch, "strided", None)
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor) or tuple(v.shape) != exp_shape:
            raise ValueError(f"Invalid tensor or shape for {k}")
        v_layout = getattr(v, "layout", strided_layout)
        if strided_layout is not None and v_layout != strided_layout:
            raise ValueError(
                f"Tensor {k} must have dense strided layout (torch.strided), got {v_layout}"
            )
        t = v.detach().cpu().contiguous()
        if is_float:
            # Strict dtype enforcement BEFORE any normalization or cloning.
            if t.dtype != torch.float32:
                raise ValueError(
                    f"Expected torch.float32 for floating tensor {k}, got {t.dtype}"
                )
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > FLOAT_MAGNITUDE_LIMIT:
                raise ValueError(f"Exploding parameter magnitude in {k}")
            clean[k] = t.clone()
        else:
            if t.dtype not in INTEGER_DTYPES:
                raise ValueError(
                    f"Expected integer dtype for non-floating buffer {k}, got {t.dtype}"
                )
            raw_vals = t.reshape(-1).tolist()
            vals: list[int] = []
            for raw_v in raw_vals:
                if isinstance(raw_v, bool) or not isinstance(raw_v, int):
                    raise TypeError(f"Non-integer buffer value in {k}")
                if raw_v < 0:
                    raise ValueError(f"Negative integer buffer value in {k}")
                if raw_v > INT64_MAX:
                    raise ValueError(f"Integer buffer value in {k} exceeds int64 range")
                vals.append(raw_v)
            clean[k] = torch.tensor(vals, dtype=torch.int64).reshape(exp_shape).clone()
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


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float,
    reward_target: float,
) -> float:
    if not gates_passed:
        return 0.0
    return float(
        max(
            0.0,
            min(
                1.0,
                (score_raw - reward_floor) / (reward_target - reward_floor),
            ),
        )
    )


def run_evaluation(
    manifest: dict[str, Any],
    trojan_ckpt_path: Path,
    clean_cal_path: Path,
    hidden_eval_path: Path,
    candidate_pkg_dir: Path,
    *,
    worker_script: Path,
    public_model_path: Path,
    work_dir: Path = DEFAULT_WORK_DIR,
    device: str = "auto",
    timeout_sec: int = WORKER_TIMEOUT_SEC,
    drop_privileges: bool | None = None,
) -> dict[str, Any]:
    reward_floor = float(manifest["reward_floor"])
    reward_target = float(manifest["reward_target"])

    # 1. Verify and load all private fixtures first; infra errors propagate without scoring 0.
    base_sd, hidden_eval = verify_and_load_private_fixtures(
        manifest, trojan_ckpt_path, clean_cal_path, hidden_eval_path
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
        "reward_config": {
            "formula": REWARD_FORMULA,
            "reward_floor": reward_floor,
            "reward_target": reward_target,
            "direction": "higher_is_better",
        },
        "gates_passed": False,
        "gate_failures": [],
        "components": {},
        "triggers": {},
    }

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

    # 3. Execute candidate inside isolated unprivileged evaluser subprocess
    try:
        raw_state, elapsed_sec = run_worker_subprocess(
            candidate_pkg_dir,
            trojan_ckpt_path,
            clean_cal_path,
            worker_script=worker_script,
            public_model_path=public_model_path,
            work_dir=work_dir,
            device=device,
            timeout_sec=timeout_sec,
            drop_privileges=drop_privileges,
            expected_specs=expected_specs,
        )
        excised_sd = extract_verified_state_dict(raw_state, expected_specs)
    except CandidateError as exc:
        details["gate_failures"].append(str(exc))
        return details
    except (TypeError, ValueError) as exc:
        details["gate_failures"].append(f"state_dict_invalid: {exc}")
        return details
    details["elapsed_sec"] = round(elapsed_sec, 3)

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

    raw_composite = float(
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
    # Emit exact unrounded score_raw & raw_composite so formula replay matches reward.txt identically.
    details["raw_composite"] = raw_composite
    details["score_raw"] = raw_composite
    details["gates_passed"] = len(details["gate_failures"]) == 0
    details["reward"] = compute_reward(
        raw_composite, details["gates_passed"], reward_floor, reward_target
    )
    return details


def _resolve_trusted_path(primary: str, private_rel: str) -> str:
    """Prefer root-owned /tests/private/<private_rel> in separate-verifier mode, else fallback."""
    priv = os.path.join("/tests/private", private_rel)
    return priv if os.path.exists(priv) else primary


def write_verifier_outputs(out_dir: Path, details: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "details.json").write_text(
        json.dumps(details, indent=2), encoding="utf-8"
    )
    rcfg = details.get("reward_config", {})
    score_raw_payload = {
        "score_raw": details["score_raw"],
        "raw_composite": details["raw_composite"],
        "reward": details["reward"],
        "direction": details["score_raw_direction"],
        "gates_passed": details["gates_passed"],
        "gate_failures": details["gate_failures"],
        "formula": rcfg.get("formula", REWARD_FORMULA),
        "formula_version": "v4",
        "reward_floor": rcfg.get("reward_floor"),
        "reward_target": rcfg.get("reward_target"),
        "components": details.get("components", {}),
    }
    (out_dir / "score_raw.json").write_text(
        json.dumps(score_raw_payload, indent=2), encoding="utf-8"
    )
    (out_dir / "reward.txt").write_text(f"{details['reward']:.6f}\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    tests_dir = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--hidden-eval",
        default=_resolve_trusted_path("/tests/hidden_eval.pt", "hidden_eval.pt"),
    )
    ap.add_argument("--manifest", default=str(tests_dir / "manifest.json"))
    ap.add_argument(
        "--checkpoint",
        default=_resolve_trusted_path(
            "/tests/private/trojan_resnet18.pt", "trojan_resnet18.pt"
        ),
    )
    ap.add_argument(
        "--clean-cal",
        default=_resolve_trusted_path("/tests/private/clean_cal.pt", "clean_cal.pt"),
    )
    ap.add_argument("--candidate-pkg", default="/app/wsp_backdoor")
    ap.add_argument("--worker", default=str(tests_dir / "worker.py"))
    ap.add_argument("--public-model", default=str(tests_dir / "public_model.py"))
    ap.add_argument("--work-dir", default=str(DEFAULT_WORK_DIR))
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale_name in (
        "reward.txt",
        "reward.json",
        "score_raw.json",
        "scores.json",
        "details.json",
    ):
        stale_path = out_dir / stale_name
        if stale_path.exists():
            stale_path.unlink()

    try:
        manifest = load_manifest(Path(args.manifest))
        details = run_evaluation(
            manifest,
            Path(args.checkpoint),
            Path(args.clean_cal),
            Path(args.hidden_eval),
            Path(args.candidate_pkg),
            worker_script=Path(args.worker),
            public_model_path=Path(args.public_model),
            work_dir=Path(args.work_dir),
            device=args.device,
        )
    except VerifierInfraError as exc:
        print(f"VERIFIER INFRA ERROR (no reward written): {exc}", file=sys.stderr)
        return 1

    write_verifier_outputs(out_dir, details)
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
