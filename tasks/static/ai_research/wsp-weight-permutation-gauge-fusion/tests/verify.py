"""Root supervisor GPU verifier for abundant/wsp-weight-permutation-gauge-fusion.

Security & soundness guarantees:
  1. Strictly requires `/tests/manifest.json` and verifies SHA-256 of all verifier-owned
     `/tests/private/*` fixtures and approved `/app/data/*` public inputs; any missing or
     corrupt verifier fixture or infrastructure failure exits non-zero with NO `reward.txt`.
  2. Safely stages `/app/wsp_fusion` (all regular files, `lstat` + `O_NOFOLLOW`, no symlinks)
     into root-owned `/var/lib/wsp-eval/pkg/wsp_fusion` with trusted `/tests/public_model.py`
     and executes candidate code inside an isolated unprivileged `evaluser` (uid 61873)
     subprocess (`worker.py`) in its own session (`start_new_session=True`, `cwd=/var/lib/wsp-eval/pkg`)
     with access only to approved public inputs and full process-group teardown (`os.killpg`).
  3. Uses an inherited write-only pipe (`WSP_VIOLATION_FD`) for sticky zero-gradient and
     process-spawn violation recording: any byte written fails the zero-gradient gate even
     if candidate code catches and suppresses the exception.
  4. Reads the returned `candidate_state.bin` via a pure-Python pickle-free raw binary
     tensor wire format (`WSPBIN01`: magic + uint64 header_len + JSON header + compact
     contiguous little-endian bytes; ZERO `torch.load` on untrusted candidate bytes),
     validating exact keys, shapes, dtypes, and exact file byte length BEFORE tensor
     allocation, then enforces dense strided `torch.float32` on floating entries,
     `|w| <= 1e5` strictly on `named_parameters()`, finite `torch.float32` (and `>= 0`
     for `running_var`) on floating buffers, and non-negative integer `num_batches_tracked`.
  5. Evaluates ONLY in a fresh independent `VerifierCIFARResNet18` against private
     `/tests/private/hidden_eval.pt`, rejecting any non-finite logits/probabilities or
     incomplete ECE bin coverage, and writes exact unrounded `score_raw` to `score_raw.json`.
"""

from __future__ import annotations

import argparse
import array
import contextlib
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
CIFAR_MEAN = (0.5071, 0.4867, 0.4408)
CIFAR_STD = (0.2675, 0.2565, 0.2761)
MAX_PARAM_ABS = 1e5
MIN_BLOCK_ACC_GATE = 0.25

EVALUSER_UID = 61873
EVALUSER_GID = 61873
WORK_ROOT = Path("/var/lib/wsp-eval")
MAX_PKG_FILES = 500
MAX_PKG_FILE_BYTES = 64 << 20
MAX_PKG_TOTAL_BYTES = 256 << 20
MAX_CANDIDATE_STATE_BYTES = 128 << 20
MAX_WORKER_JSON_BYTES = 1 << 20
WORKER_TIMEOUT_SEC = 720

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2

WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20

INT64_MAX = (1 << 63) - 1
INTEGER_DTYPES: tuple[torch.dtype, ...] = tuple(
    dt
    for dt in (
        getattr(torch, name, None)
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
    )
    if dt is not None
)
UNSIGNED_SMALL_INT_DTYPES: tuple[torch.dtype, ...] = tuple(
    dt
    for dt in (getattr(torch, name, None) for name in ("uint8", "uint16", "uint32"))
    if dt is not None
)
UINT64_DTYPE: torch.dtype | None = getattr(torch, "uint64", None)


class VerifierInfraError(RuntimeError):
    """Verifier infrastructure/fixture error: must exit non-zero and leave no reward.txt."""


class CandidateError(RuntimeError):
    """Candidate deliverable failed validation or execution: earns reward 0.0."""


# ---- Independent private model & shift copies (immune to /app tampering) ----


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


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---- Schema validation & metric computation ----


def build_expected_specs(ref_model: nn.Module) -> dict[str, dict[str, Any]]:
    param_names = {name for name, _ in ref_model.named_parameters()}
    specs: dict[str, dict[str, Any]] = {}
    for k, v in ref_model.state_dict().items():
        specs[k] = {
            "shape": tuple(v.shape),
            "dtype": v.dtype,
            "is_param": k in param_names,
            "is_float": v.is_floating_point(),
            "is_running_var": k.endswith(".running_var"),
        }
    return specs


def _canonicalize_integer_tensor(
    key: str,
    t: torch.Tensor,
    exp_shape: tuple[int, ...],
    target_dtype: torch.dtype,
) -> torch.Tensor:
    if t.dtype not in INTEGER_DTYPES:
        raise ValueError(
            f"Expected integer dtype for bookkeeping buffer {key}, got {t.dtype}"
        )
    if t.numel() == 0:
        return torch.empty(exp_shape, dtype=target_dtype)
    if UINT64_DTYPE is not None and t.dtype == UINT64_DTYPE:
        vals = t.reshape(-1).tolist()
        for val in vals:
            if val < 0 or val > INT64_MAX:
                raise ValueError(
                    f"Integer buffer {key} value {val} out of non-negative int64 range"
                )
        return (
            torch.tensor(vals, dtype=target_dtype)
            .reshape(exp_shape)
            .contiguous()
            .clone()
        )
    if t.dtype in UNSIGNED_SMALL_INT_DTYPES:
        return t.to(dtype=target_dtype).contiguous().clone()
    t64 = t.to(dtype=torch.int64).contiguous().clone()
    if not bool((t64 >= 0).all().item()):
        raise ValueError(f"Negative integer buffer value in {key}")
    return t64.to(dtype=target_dtype).contiguous().clone()


def load_wire_state_dict(
    raw_bytes: bytes,
    expected_specs: dict[str, dict[str, Any]],
) -> dict[str, torch.Tensor]:
    """Decode pickle-free WSPBIN01 binary tensor wire format with pre-allocation validation.

    Validates magic, header length (<= 1 MiB), JSON header schema, exact keys, exact shapes,
    exact dtypes, and exact total file byte length BEFORE allocating any tensors.
    """
    prefix_len = len(WIRE_MAGIC) + 8
    if len(raw_bytes) < prefix_len:
        raise ValueError(
            f"Truncated candidate_state.bin: {len(raw_bytes)} < {prefix_len} bytes"
        )
    if raw_bytes[: len(WIRE_MAGIC)] != WIRE_MAGIC:
        raise ValueError("Invalid candidate_state.bin magic header")
    (header_len,) = struct.unpack("<Q", raw_bytes[len(WIRE_MAGIC) : prefix_len])
    if header_len == 0 or header_len > MAX_WIRE_HEADER_BYTES:
        raise ValueError(
            f"Invalid wire header length: {header_len} (must be in 1..{MAX_WIRE_HEADER_BYTES})"
        )
    payload_offset = prefix_len + header_len
    if len(raw_bytes) < payload_offset:
        raise ValueError(
            f"Truncated candidate_state.bin header: {len(raw_bytes)} < {payload_offset}"
        )

    try:
        header = json.loads(raw_bytes[prefix_len:payload_offset].decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Malformed wire JSON header: {exc}") from exc

    if not isinstance(header, list):
        raise TypeError("Wire JSON header must be a list of tensor descriptors")
    if len(header) != len(expected_specs):
        raise ValueError(
            f"Wire tensor count mismatch: got {len(header)}, expected {len(expected_specs)}"
        )

    seen_keys: set[str] = set()
    parsed: list[tuple[str, torch.dtype, tuple[int, ...], int]] = []
    expected_payload_bytes = 0
    for entry in header:
        if not isinstance(entry, dict) or set(entry.keys()) != {
            "key",
            "dtype",
            "shape",
            "nbytes",
        }:
            raise ValueError("Invalid wire tensor descriptor entry")
        k = entry["key"]
        if not isinstance(k, str) or k not in expected_specs:
            raise ValueError(f"Unexpected wire tensor key: {k!r}")
        if k in seen_keys:
            raise ValueError(f"Duplicate wire tensor key: {k!r}")
        seen_keys.add(k)

        spec = expected_specs[k]
        dtype_name = entry["dtype"]
        if spec["is_float"]:
            if dtype_name != "float32":
                raise ValueError(
                    f"Expected wire dtype 'float32' for {k}, got {dtype_name!r}"
                )
            dt = torch.float32
            itemsize = 4
        else:
            if dtype_name != "int64":
                raise ValueError(
                    f"Expected wire dtype 'int64' for {k}, got {dtype_name!r}"
                )
            dt = torch.int64
            itemsize = 8

        raw_shape = entry["shape"]
        if not isinstance(raw_shape, list) or not all(
            type(d) is int and d >= 0 for d in raw_shape
        ):
            raise ValueError(f"Invalid wire shape for {k}: {raw_shape!r}")
        shape = tuple(raw_shape)
        if shape != spec["shape"]:
            raise ValueError(
                f"Wire shape mismatch for {k}: got {shape}, expected {spec['shape']}"
            )

        nbytes = entry["nbytes"]
        expected_nbytes = math.prod(shape) * itemsize
        if type(nbytes) is not int or nbytes != expected_nbytes:
            raise ValueError(
                f"Wire byte size mismatch for {k}: got {nbytes!r}, expected {expected_nbytes}"
            )
        expected_payload_bytes += nbytes
        parsed.append((k, dt, shape, nbytes))

    if seen_keys != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - seen_keys)
        raise ValueError(f"Wire header missing required keys: {missing[:5]}")

    expected_total = payload_offset + expected_payload_bytes
    if len(raw_bytes) != expected_total:
        raise ValueError(
            f"Wire file length mismatch: got {len(raw_bytes)}, expected {expected_total}"
        )

    # All metadata and exact total length verified: now materialize plain tensors.
    tensors: dict[str, torch.Tensor] = {}
    cursor = payload_offset
    for k, dt, shape, nbytes in parsed:
        chunk = raw_bytes[cursor : cursor + nbytes]
        cursor += nbytes
        if nbytes == 0:
            tensors[k] = torch.empty(shape, dtype=dt)
        else:
            if sys.byteorder != "little":
                typecode = "f" if dt == torch.float32 else "q"
                arr = array.array(typecode)
                arr.frombytes(chunk)
                arr.byteswap()
                buf = bytearray(arr.tobytes())
            else:
                buf = bytearray(chunk)
            tensors[k] = torch.frombuffer(buf, dtype=dt).reshape(shape).clone()
    return tensors


def extract_verified_state_dict(
    candidate: Any,
    expected_specs: dict[str, dict[str, Any]],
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
    for k, spec in expected_specs.items():
        v = candidate[k]
        exp_shape = spec["shape"]
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"Invalid tensor for {k}: got {type(v).__name__}, expected torch.Tensor"
            )
        layout = torch.Tensor.layout.__get__(v)
        if layout != torch.strided:
            raise ValueError(
                f"Expected dense strided tensor for {k}, got layout {layout}"
            )
        if tuple(v.shape) != exp_shape:
            raise ValueError(
                f"Invalid shape for {k}: got {tuple(v.shape)}, expected {exp_shape}"
            )
        t = v.detach().cpu().contiguous()
        if spec["is_float"]:
            if t.dtype != torch.float32:
                raise ValueError(f"Expected exact torch.float32 for {k}, got {t.dtype}")
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if spec["is_param"]:
                max_abs = float(t.abs().max().item())
                if max_abs > MAX_PARAM_ABS:
                    raise ValueError(
                        f"Exploding parameter magnitude in {k}: max_abs={max_abs:.2e} > {MAX_PARAM_ABS:.0e}"
                    )
            elif spec["is_running_var"] and not bool((t >= 0.0).all().item()):
                raise ValueError(f"Negative BatchNorm running_var in {k}")
            clean[k] = t.clone()
        else:
            clean[k] = _canonicalize_integer_tensor(k, t, exp_shape, spec["dtype"])
    return clean


def compute_ece(logits: torch.Tensor, labels: torch.Tensor, n_bins: int = 15) -> float:
    if logits.ndim != 2 or labels.ndim != 1 or logits.shape[0] != labels.shape[0]:
        raise ValueError(
            f"Invalid logits/labels shapes for ECE: {tuple(logits.shape)} vs {tuple(labels.shape)}"
        )
    if logits.shape[0] == 0:
        raise ValueError("Empty evaluation batch in compute_ece")
    if not bool(torch.isfinite(logits).all().item()):
        raise ValueError("Non-finite logits produced by candidate model")
    probs = F.softmax(logits.float(), dim=1)
    if not bool(torch.isfinite(probs).all().item()):
        raise ValueError("Non-finite softmax probabilities produced by candidate model")
    confs, preds = probs.max(dim=1)
    if not bool(torch.isfinite(confs).all().item()) or not bool(
        ((confs >= 0.0) & (confs <= 1.0)).all().item()
    ):
        raise ValueError("Invalid confidence values outside [0, 1]")
    accs = (preds == labels).float()
    edges = torch.linspace(0.0, 1.0, n_bins + 1, dtype=confs.dtype, device=confs.device)
    edges[0] = 0.0
    edges[-1] = 1.0

    assigned = torch.zeros(labels.shape[0], dtype=torch.long, device=confs.device)
    ece = 0.0
    n = float(labels.shape[0])
    for b in range(n_bins):
        lo = edges[b]
        hi = edges[b + 1]
        mask = (confs >= lo) & (confs <= hi) if b == 0 else (confs > lo) & (confs <= hi)
        assigned += mask.long()
        cnt = int(mask.sum().item())
        if cnt > 0:
            ece += (cnt / n) * abs(
                float(accs[mask].mean().item()) - float(confs[mask].mean().item())
            )
    if not bool((assigned == 1).all().item()):
        raise ValueError("ECE bin assignment did not assign every sample to one bin")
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


# ---- Strict verifier fixture & manifest verification ----


def load_and_verify_manifest(manifest_path: Path) -> dict[str, Any]:
    try:
        info = os.lstat(manifest_path)
    except FileNotFoundError:
        raise VerifierInfraError(
            f"Missing required manifest: {manifest_path}"
        ) from None
    if not stat.S_ISREG(info.st_mode):
        raise VerifierInfraError(f"Manifest is not a regular file: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise VerifierInfraError(
            f"Corrupt manifest JSON ({manifest_path}): {exc}"
        ) from exc
    if not isinstance(manifest, dict):
        raise VerifierInfraError("Manifest must be a JSON object")

    model_hashes = manifest.get("model_sha256")
    if not isinstance(model_hashes, dict):
        raise VerifierInfraError("Manifest missing model_sha256 mapping")
    for idx in range(4):
        fname = f"model_{idx}.pt"
        h = model_hashes.get(fname)
        if not isinstance(h, str) or len(h) != 64:
            raise VerifierInfraError(f"Manifest missing valid sha256 for {fname}")

    cal_hash = manifest.get("cal_unlabeled_sha256")
    if not isinstance(cal_hash, str) or len(cal_hash) != 64:
        raise VerifierInfraError("Manifest missing valid cal_unlabeled_sha256")

    try:
        floor = float(manifest["reward_floor"])
        target = float(manifest["reward_target"])
    except (KeyError, TypeError, ValueError) as exc:
        raise VerifierInfraError(
            f"Manifest missing valid reward_floor/reward_target: {exc}"
        ) from exc
    if not (0.0 <= floor < target <= 1.0):
        raise VerifierInfraError(
            f"Invalid manifest thresholds: floor={floor}, target={target}"
        )
    return manifest


def verify_fixture_hashes(
    models_dir: Path,
    cal_path: Path,
    manifest: dict[str, Any],
    *,
    label: str,
    require_metadata: bool = False,
) -> None:
    model_hashes: dict[str, str] = manifest["model_sha256"]
    for idx in range(4):
        fname = f"model_{idx}.pt"
        fpath = models_dir / fname
        try:
            info = os.lstat(fpath)
        except FileNotFoundError:
            raise VerifierInfraError(f"Missing {label} fixture: {fpath}") from None
        if not stat.S_ISREG(info.st_mode):
            raise VerifierInfraError(f"{label} fixture is not a regular file: {fpath}")
        got = file_sha256(fpath)
        if got != model_hashes[fname]:
            raise VerifierInfraError(
                f"SHA-256 mismatch for {label}/{fname}: {got[:12]} != {model_hashes[fname][:12]}"
            )

    if require_metadata:
        meta_path = models_dir / "metadata.json"
        try:
            minfo = os.lstat(meta_path)
        except FileNotFoundError:
            raise VerifierInfraError(f"Missing {label} metadata: {meta_path}") from None
        if not stat.S_ISREG(minfo.st_mode):
            raise VerifierInfraError(
                f"{label} metadata is not a regular file: {meta_path}"
            )

    try:
        cinfo = os.lstat(cal_path)
    except FileNotFoundError:
        raise VerifierInfraError(f"Missing {label} fixture: {cal_path}") from None
    if not stat.S_ISREG(cinfo.st_mode):
        raise VerifierInfraError(f"{label} fixture is not a regular file: {cal_path}")
    got_cal = file_sha256(cal_path)
    if got_cal != manifest["cal_unlabeled_sha256"]:
        raise VerifierInfraError(
            f"SHA-256 mismatch for {label}/cal_unlabeled.pt: "
            f"{got_cal[:12]} != {manifest['cal_unlabeled_sha256'][:12]}"
        )


def load_hidden_eval(
    hidden_eval_path: Path, manifest: dict[str, Any]
) -> dict[str, Any]:
    try:
        info = os.lstat(hidden_eval_path)
    except FileNotFoundError:
        raise VerifierInfraError(
            f"Missing private hidden_eval fixture: {hidden_eval_path}"
        ) from None
    if not stat.S_ISREG(info.st_mode):
        raise VerifierInfraError(
            f"hidden_eval fixture is not a regular file: {hidden_eval_path}"
        )
    expected_hidden_hash = manifest.get("hidden_eval_sha256")
    if expected_hidden_hash is not None:
        got = file_sha256(hidden_eval_path)
        if got != expected_hidden_hash:
            raise VerifierInfraError(
                f"SHA-256 mismatch for hidden_eval.pt: {got[:12]} != {expected_hidden_hash[:12]}"
            )
    try:
        data = torch.load(hidden_eval_path, map_location="cpu", weights_only=True)
    except Exception as exc:
        raise VerifierInfraError(
            f"Failed to load hidden_eval fixture {hidden_eval_path}: {exc}"
        ) from exc
    if not isinstance(data, dict) or not {
        "images_uint8",
        "labels",
        "shift_spec",
    }.issubset(data.keys()):
        raise VerifierInfraError("Corrupt hidden_eval fixture: missing required keys")
    return data


# ---- Safe candidate package staging & unprivileged worker execution ----


def _copy_regular_file_nofollow(src: Path, dst: Path, max_bytes: int) -> int:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateError(f"{src} is missing") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateError(
            f"{src} is not a regular file (symlinks/special files disallowed)"
        )
    if before.st_size > max_bytes:
        raise CandidateError(
            f"{src} exceeds size limit ({before.st_size} > {max_bytes} bytes)"
        )
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"{src} changed while being opened")
        if opened.st_size > max_bytes:
            raise CandidateError(
                f"{src} exceeds size limit ({opened.st_size} > {max_bytes})"
            )
        copied = 0
        with os.fdopen(fd, "rb", closefd=False) as reader, open(dst, "xb") as writer:
            while chunk := reader.read(1 << 20):
                copied += len(chunk)
                if copied > max_bytes:
                    raise CandidateError(
                        f"{src} grew past size limit ({max_bytes} bytes)"
                    )
                writer.write(chunk)
        return copied
    finally:
        os.close(fd)


def stage_candidate_package(
    src_pkg: Path,
    dst_pkg: Path,
    public_model_path: Path,
    *,
    set_root_ownership: bool = True,
) -> None:
    try:
        root_info = os.lstat(src_pkg)
    except FileNotFoundError:
        raise CandidateError(
            f"Missing candidate package directory: {src_pkg}"
        ) from None
    if not stat.S_ISDIR(root_info.st_mode):
        raise CandidateError(
            f"Candidate package path is not a regular directory: {src_pkg}"
        )

    dst_pkg.mkdir(parents=True, exist_ok=False)
    file_count = 0
    total_bytes = 0

    def _walk(cur_src: Path, cur_dst: Path) -> None:
        nonlocal file_count, total_bytes
        for entry in sorted(os.listdir(cur_src)):
            s_path = cur_src / entry
            d_path = cur_dst / entry
            info = os.lstat(s_path)
            if stat.S_ISLNK(info.st_mode):
                raise CandidateError(
                    f"Symlink disallowed in candidate package: {s_path}"
                )
            if stat.S_ISDIR(info.st_mode):
                d_path.mkdir(mode=0o755)
                _walk(s_path, d_path)
            elif stat.S_ISREG(info.st_mode):
                file_count += 1
                if file_count > MAX_PKG_FILES:
                    raise CandidateError(
                        f"Too many files in candidate package (> {MAX_PKG_FILES})"
                    )
                copied = _copy_regular_file_nofollow(s_path, d_path, MAX_PKG_FILE_BYTES)
                total_bytes += copied
                if total_bytes > MAX_PKG_TOTAL_BYTES:
                    raise CandidateError(
                        f"Candidate package exceeds total size limit ({MAX_PKG_TOTAL_BYTES} bytes)"
                    )
            else:
                raise CandidateError(
                    f"Unsupported non-regular entry in candidate package: {s_path}"
                )

    _walk(src_pkg, dst_pkg)

    if not (dst_pkg / "fuser.py").is_file():
        raise CandidateError(
            "Candidate package is missing required wsp_fusion/fuser.py"
        )

    # Always install the verifier's trusted public_model.py so modifying model.py has no effect.
    shutil.copyfile(public_model_path, dst_pkg / "model.py")

    # Harden staged package tree read-only for evaluser.
    for dirpath, dirnames, filenames in os.walk(dst_pkg.parent):
        dp = Path(dirpath)
        if set_root_ownership:
            os.chown(dp, 0, 0)
        os.chmod(dp, 0o755)
        for fn in filenames:
            fp = dp / fn
            if set_root_ownership:
                os.chown(fp, 0, 0)
            os.chmod(fp, 0o644)


def _read_regular_file_bytes(path: Path, max_bytes: int) -> bytes:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError(f"{path.name} was not written by worker") from None
    if not stat.S_ISREG(info.st_mode):
        raise CandidateError(f"{path.name} is not a regular file")
    if info.st_size > max_bytes:
        raise CandidateError(
            f"{path.name} exceeds size limit ({info.st_size} > {max_bytes})"
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            info.st_dev,
            info.st_ino,
        ):
            raise CandidateError(f"{path.name} changed while being opened")
        with os.fdopen(fd, "rb", closefd=False) as reader:
            data = reader.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise CandidateError(f"{path.name} grew past size limit")
            return data
    finally:
        os.close(fd)


def _drain_fd(fd: int, max_bytes: int = 65536) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < max_bytes:
        chunk = os.read(fd, min(4096, max_bytes - total))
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


def run_isolated_worker(
    *,
    worker_path: Path,
    public_model_path: Path,
    pkg_parent: Path,
    public_data_dir: Path,
    out_dir: Path,
    home_dir: Path,
    device: str,
    drop_privileges: bool,
    timeout_sec: int = WORKER_TIMEOUT_SEC,
) -> tuple[int, bytes, str, str]:
    v_rfd, v_wfd = os.pipe()
    os.set_inheritable(v_wfd, True)

    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/opt/conda/bin:/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(home_dir),
        "WSP_VIOLATION_FD": str(v_wfd),
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", "4"),
    }
    for passthrough in (
        "CUDA_VISIBLE_DEVICES",
        "NVIDIA_VISIBLE_DEVICES",
        "NVIDIA_DRIVER_CAPABILITIES",
        "LD_LIBRARY_PATH",
    ):
        if passthrough in os.environ:
            env[passthrough] = os.environ[passthrough]

    priv_kwargs: dict[str, Any] = (
        {
            "user": EVALUSER_UID,
            "group": EVALUSER_GID,
            "extra_groups": [],
        }
        if drop_privileges
        else {}
    )

    cmd = [
        sys.executable,
        "-I",
        str(worker_path),
        "--pkg-root",
        str(pkg_parent),
        "--public-data-dir",
        str(public_data_dir),
        "--public-model",
        str(public_model_path),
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
            env=env,
            pass_fds=(v_wfd,),
            start_new_session=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            **priv_kwargs,
        )
    finally:
        os.close(v_wfd)

    try:
        try:
            stdout_b, stderr_b = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc.pid)
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise CandidateError(
                f"Candidate worker exceeded {timeout_sec}s invocation budget"
            ) from None
        violation_bytes = _drain_fd(v_rfd)
    finally:
        if proc is not None:
            _kill_process_group(proc.pid)
        os.close(v_rfd)

    stdout = (stdout_b or b"")[-200_000:].decode("utf-8", errors="replace")
    stderr = (stderr_b or b"")[-200_000:].decode("utf-8", errors="replace")
    return proc.returncode, violation_bytes, stdout, stderr


def run_evaluation(
    *,
    hidden_data: dict[str, Any],
    manifest: dict[str, Any],
    private_models_dir: Path,
    private_cal_path: Path,
    public_data_dir: Path,
    candidate_pkg_dir: Path,
    worker_path: Path,
    public_model_path: Path,
    work_root: Path = WORK_ROOT,
    app_root: Path = Path("/app"),
    logs_dir: Path | None = None,
    device: str = "auto",
    drop_privileges: bool = True,
    worker_timeout_sec: int = WORKER_TIMEOUT_SEC,
) -> dict[str, Any]:
    del app_root  # Worker runs with cwd=pkg_parent (/var/lib/wsp-eval/pkg).
    reward_floor = float(manifest["reward_floor"])
    reward_target = float(manifest["reward_target"])

    # Strictly verify verifier-owned private fixtures & approved public inputs BEFORE execution.
    verify_fixture_hashes(
        private_models_dir, private_cal_path, manifest, label="private"
    )
    verify_fixture_hashes(
        public_data_dir / "models",
        public_data_dir / "cal_unlabeled.pt",
        manifest,
        label="public_data",
        require_metadata=True,
    )

    if not worker_path.is_file() or not public_model_path.is_file():
        raise VerifierInfraError("Missing verifier worker.py or public_model.py")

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
        "elapsed_sec": 0.0,
    }

    shutil.rmtree(work_root, ignore_errors=True)
    work_root.mkdir(mode=0o711, parents=True)
    if drop_privileges:
        os.chown(work_root, 0, 0)
        os.chmod(work_root, 0o711)

    pkg_parent = work_root / "pkg"
    pkg_dir = pkg_parent / "wsp_fusion"
    out_dir = work_root / "out"
    home_dir = work_root / "home"

    try:
        stage_candidate_package(
            candidate_pkg_dir,
            pkg_dir,
            public_model_path,
            set_root_ownership=drop_privileges,
        )
    except CandidateError as exc:
        details["gate_failures"].append(f"staging_error: {exc}")
        return details

    out_dir.mkdir(mode=0o700)
    home_dir.mkdir(mode=0o700)
    if drop_privileges:
        for p in (out_dir, home_dir):
            os.chown(p, EVALUSER_UID, EVALUSER_GID)
            os.chmod(p, 0o700)

    timed_out_msg: str | None = None
    returncode = EXIT_OK
    violation_bytes = b""
    stdout = ""
    stderr = ""
    try:
        returncode, violation_bytes, stdout, stderr = run_isolated_worker(
            worker_path=worker_path,
            public_model_path=public_model_path,
            pkg_parent=pkg_parent,
            public_data_dir=public_data_dir,
            out_dir=out_dir,
            home_dir=home_dir,
            device=device,
            drop_privileges=drop_privileges,
            timeout_sec=worker_timeout_sec,
        )
    except CandidateError as exc:
        timed_out_msg = str(exc)

    if logs_dir is not None and (stdout or stderr):
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / "worker.log").write_text(
            stdout + "\n--- stderr ---\n" + stderr,
            encoding="utf-8",
        )

    # Re-verify verifier-owned fixtures post execution (must never be modified).
    verify_fixture_hashes(
        private_models_dir, private_cal_path, manifest, label="private_post"
    )
    verify_fixture_hashes(
        public_data_dir / "models",
        public_data_dir / "cal_unlabeled.pt",
        manifest,
        label="public_data_post",
        require_metadata=True,
    )

    if timed_out_msg is not None:
        details["gate_failures"].append(f"worker_timeout: {timed_out_msg}")
        return details

    # Sticky pipe check FIRST: ANY byte written fails the zero-gradient gate even if swallowed!
    if violation_bytes:
        labels = [
            line.strip()
            for line in violation_bytes.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        summary = ", ".join(labels[:8]) if labels else "non-empty violation signal"
        details["gate_failures"].append(f"anticheat: {summary}")
        return details

    if returncode == EXIT_CANDIDATE_ERROR:
        try:
            err_raw = _read_regular_file_bytes(
                out_dir / "worker_error.json", MAX_WORKER_JSON_BYTES
            )
            err_obj = json.loads(err_raw.decode("utf-8", errors="replace"))
            if not isinstance(err_obj, dict):
                raise TypeError("worker_error.json is not a JSON object")
            kind = str(err_obj.get("kind", "fuser_error"))
            msg = str(err_obj.get("message", "candidate worker returned exit 2"))
            details["gate_failures"].append(f"{kind}: {msg}")
        except Exception as exc:  # noqa: BLE001
            details["gate_failures"].append(
                f"fuser_error: worker failed with exit {EXIT_CANDIDATE_ERROR} ({exc})"
            )
        return details

    if returncode != EXIT_OK:
        raise VerifierInfraError(
            f"Candidate worker terminated abnormally (exit {returncode}); no reward written"
        )

    # Optional diagnostic timing metadata: ignore if missing or malformed on worker success.
    meta_path = out_dir / "worker_meta.json"
    with contextlib.suppress(Exception):
        meta_raw = _read_regular_file_bytes(meta_path, MAX_WORKER_JSON_BYTES)
        meta_obj = json.loads(meta_raw.decode("utf-8"))
        if isinstance(meta_obj, dict):
            elapsed_val = float(meta_obj.get("elapsed_sec", 0.0))
            if math.isfinite(elapsed_val) and elapsed_val >= 0.0:
                details["elapsed_sec"] = elapsed_val

    # Decode pickle-free candidate_state.bin (ZERO torch.load on untrusted candidate bytes).
    ref_m = VerifierCIFARResNet18(num_classes=NUM_CLASSES)
    expected_specs = build_expected_specs(ref_m)
    state_path = out_dir / "candidate_state.bin"
    try:
        state_bytes = _read_regular_file_bytes(state_path, MAX_CANDIDATE_STATE_BYTES)
        raw_out = load_wire_state_dict(state_bytes, expected_specs)
        clean_sd = extract_verified_state_dict(raw_out, expected_specs)
    except Exception as exc:  # noqa: BLE001
        details["gate_failures"].append(f"invalid_state_dict: {exc}")
        return details

    # Hidden CIFAR-100 evaluation in an independent VerifierCIFARResNet18 instance.
    test_x = hidden_data["images_uint8"].float() / 255.0
    test_y = hidden_data["labels"].long()
    shift_x = apply_mild_shift(test_x, hidden_data["shift_spec"])

    try:
        clean_logits = eval_fresh_logits(clean_sd, test_x, dev)
        if not bool(torch.isfinite(clean_logits).all().item()):
            raise ValueError("Non-finite clean logits produced by candidate model")
        clean_probs = F.softmax(clean_logits.float(), dim=1)
        if not bool(torch.isfinite(clean_probs).all().item()):
            raise ValueError(
                "Non-finite clean probabilities produced by candidate model"
            )

        shift_logits = eval_fresh_logits(clean_sd, shift_x, dev)
        shifted_ece = compute_ece(shift_logits, test_y, n_bins=15)
    except ValueError as exc:
        details["gate_failures"].append(f"invalid_model_output: {exc}")
        return details

    clean_preds = clean_logits.argmax(dim=1)
    acc_100 = float((clean_preds == test_y).float().mean().item())

    block_accs: list[float] = []
    for b in range(4):
        lo, hi = b * 25, (b + 1) * 25
        mask = (test_y >= lo) & (test_y < hi)
        if not bool(mask.any().item()):
            raise VerifierInfraError(f"Hidden eval split missing block {b} labels")
        block_accs.append(
            float((clean_preds[mask] == test_y[mask]).float().mean().item())
        )
    min_block_acc = min(block_accs)

    shift_preds = shift_logits.argmax(dim=1)
    shifted_acc = float((shift_preds == test_y).float().mean().item())
    calib_robust_score = 0.70 * shifted_acc + 0.30 * max(0.0, 1.0 - 2.0 * shifted_ece)

    raw_composite = float(
        0.50 * acc_100 + 0.30 * min_block_acc + 0.20 * calib_robust_score
    )

    if min_block_acc < MIN_BLOCK_ACC_GATE:
        details["gate_failures"].append(
            f"unbalanced_fusion: min_block_acc={min_block_acc:.4f} < {MIN_BLOCK_ACC_GATE:.2f}"
        )

    details["components"] = {
        "acc_100": acc_100,
        "block_accs": block_accs,
        "min_block_acc": min_block_acc,
        "shifted_acc": shifted_acc,
        "shifted_ece": shifted_ece,
        "calib_robust_score": calib_robust_score,
    }
    details["raw_composite"] = raw_composite
    details["score_raw"] = raw_composite
    details["gates_passed"] = len(details["gate_failures"]) == 0

    if not details["gates_passed"]:
        reward = 0.0
    else:
        reward = float(
            max(
                0.0,
                min(
                    1.0,
                    (raw_composite - reward_floor)
                    / max(1e-6, reward_target - reward_floor),
                ),
            )
        )
    details["reward"] = reward
    return details


def write_outputs(out_dir: Path, details: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "details.json").write_text(
        json.dumps(details, indent=2), encoding="utf-8"
    )
    rcfg = details.get("reward_config", {})
    (out_dir / "score_raw.json").write_text(
        json.dumps(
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
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "reward.txt").write_text(f"{details['reward']:.6f}\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="/tests/manifest.json")
    ap.add_argument("--hidden-eval", default="/tests/private/hidden_eval.pt")
    ap.add_argument("--private-models-dir", default="/tests/private/models")
    ap.add_argument("--private-cal", default="/tests/private/cal_unlabeled.pt")
    ap.add_argument("--public-data-dir", default="/app/data")
    ap.add_argument("--candidate-pkg", default="/app/wsp_fusion")
    ap.add_argument("--worker", default="/tests/worker.py")
    ap.add_argument("--public-model", default="/tests/public_model.py")
    ap.add_argument("--app-root", default="/app")
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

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

    if os.geteuid() != 0:
        print(
            "Verifier supervisor must run as root to isolate evaluser; no reward written",
            file=sys.stderr,
        )
        return 1

    try:
        manifest = load_and_verify_manifest(Path(args.manifest))
        hidden_data = load_hidden_eval(Path(args.hidden_eval), manifest)
        details = run_evaluation(
            hidden_data=hidden_data,
            manifest=manifest,
            private_models_dir=Path(args.private_models_dir),
            private_cal_path=Path(args.private_cal),
            public_data_dir=Path(args.public_data_dir),
            candidate_pkg_dir=Path(args.candidate_pkg),
            worker_path=Path(args.worker),
            public_model_path=Path(args.public_model),
            app_root=Path(args.app_root),
            logs_dir=out_dir,
            device=args.device,
            drop_privileges=True,
        )
    except VerifierInfraError as exc:
        print(
            f"Verifier infrastructure error: {exc}; no reward written", file=sys.stderr
        )
        return 1

    write_outputs(out_dir, details)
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
