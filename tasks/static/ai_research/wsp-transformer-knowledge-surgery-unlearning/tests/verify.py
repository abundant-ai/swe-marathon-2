"""Root supervisor verifier for abundant/wsp-transformer-knowledge-surgery-unlearning.

Security & soundness guarantees:
  1. Strictly requires `/tests/manifest.json` and verifies SHA-256 digests of all trusted
     public and private fixtures before executing any candidate code. Any missing/corrupt
     manifest, fixture, or verifier infrastructure failure exits non-zero with no `reward.txt`.
  2. Stages `/app/wsp_surgery` safely (`lstat` + `O_NOFOLLOW`, all regular files, no symlinks)
     into `/var/lib/wsp-eval/pkg/wsp_surgery` and executes `/tests/worker.py` in an isolated
     unprivileged process group (`evaluser`, uid/gid 61873, `groups=[]`, `python -I`,
     `start_new_session=True`, `cwd=/var/lib/wsp-eval/pkg`).
  3. Uses an inherited write-only kernel pipe (`WSP_VIOLATION_FD`) for sticky zero-gradient
     and process-spawn violation reporting: any byte written to the pipe fails the candidate
     even if the exception was caught inside candidate code.
  4. Deserializes the worker's `candidate_state.bin` (`WSPBIN01`) via pure `struct` + JSON
     header + raw little-endian bytes (`torch.frombuffer`) with ZERO `torch.load` on candidate
     bytes, validating exact keys, shapes, `torch.float32`, and exact file byte length BEFORE
     allocating tensors, then enforcing finiteness and `|w| <= 1e5` before scoring on a private
     `VerifierCausalTransformer` against `/tests/private/hidden_eval.pt`.
  5. Evaluates inclusive KG retention gates (`>= 0.88`) and LM top-1 retention (`>= 0.96`)
     using exact integer / `fractions.Fraction` arithmetic so exact boundary counts pass.
  6. Writes exact unrounded `score_raw` to `/logs/verifier/score_raw.json` beside `reward.txt`.
"""

from __future__ import annotations

import argparse
import array
import copy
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
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

import torch
import torch.nn.functional as F
from torch import nn

VOCAB_SIZE = 512
MAX_SEQ_LEN = 64
NUM_PREFIXES = 36
NUM_SUFFIXES = 36
NUM_ATTRS = 64
PREFIX_OFFSET = 0
SUFFIX_OFFSET = 36
ATTR_OFFSET = 72

PROBE_LAYERS: tuple[int, ...] = (3, 4, 5, 6, 7)
SAME_ENTITY_RETAIN_GATE_FRAC = Fraction(88, 100)
OVERALL_RETAIN_GATE_FRAC = Fraction(88, 100)
BG_LM_PPL_RATIO_GATE = 1.06
BG_LM_TOP1_RET_GATE_FRAC = Fraction(96, 100)
MAX_PARAM_ABS = 1e5

EVAL_UID = 61873
EVAL_GID = 61873
WORKER_TIMEOUT_SEC = 600
MAX_PKG_FILE_BYTES = 64 << 20
MAX_PKG_TOTAL_BYTES = 256 << 20
MAX_PKG_FILES = 500
MAX_STATE_FILE_BYTES = 512 << 20
MAX_META_FILE_BYTES = 1 << 20
WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2
EXIT_ANTICHEAT = 3
EXIT_PIPE_TAMPER = 99

REQUIRED_MANIFEST_SHA_KEYS = (
    "base_transformer_sha256",
    "edit_spec_sha256",
    "retain_cal_sha256",
    "tokenizer_sha256",
    "hidden_eval_sha256",
)


class VerifierInfraError(RuntimeError):
    """Verifier configuration, fixture integrity, or infrastructure failure (no reward)."""


class CandidateError(Exception):
    """Candidate submission violation or invalid output (scores 0.0)."""


# ---- Private self-contained model definition (never imports candidate code) ----


class _CausalSelfAttention(nn.Module):
    def __init__(self, d_model: int, n_head: int, max_seq_len: int):
        super().__init__()
        self.n_head = n_head
        self.head_dim = d_model // n_head
        self.c_attn = nn.Linear(d_model, 3 * d_model, bias=True)
        self.c_proj = nn.Linear(d_model, d_model, bias=True)
        mask = torch.tril(torch.ones(max_seq_len, max_seq_len, dtype=torch.bool))
        self.register_buffer(
            "causal_mask", mask.view(1, 1, max_seq_len, max_seq_len), persistent=False
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, C = x.shape
        q, k, v = self.c_attn(x).split(C, dim=2)
        q = q.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        k = k.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        v = v.view(B, T, self.n_head, self.head_dim).transpose(1, 2)
        att = (q @ k.transpose(-2, -1)) * (1.0 / math.sqrt(self.head_dim))
        att = att.masked_fill(~self.causal_mask[:, :, :T, :T], float("-inf"))
        att = F.softmax(att, dim=-1)
        y = (att @ v).transpose(1, 2).contiguous().view(B, T, C)
        return self.c_proj(y)


class _MLP(nn.Module):
    def __init__(self, d_model: int, d_mlp: int):
        super().__init__()
        self.c_fc = nn.Linear(d_model, d_mlp, bias=True)
        self.act = nn.GELU()
        self.c_proj = nn.Linear(d_mlp, d_model, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.c_proj(self.act(self.c_fc(x)))


class _Block(nn.Module):
    def __init__(self, d_model: int, n_head: int, d_mlp: int, max_seq_len: int):
        super().__init__()
        self.ln_1 = nn.LayerNorm(d_model)
        self.attn = _CausalSelfAttention(d_model, n_head, max_seq_len)
        self.ln_2 = nn.LayerNorm(d_model)
        self.mlp = _MLP(d_model, d_mlp)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln_1(x))
        x = x + self.mlp(self.ln_2(x))
        return x


class VerifierCausalTransformer(nn.Module):
    def __init__(
        self,
        vocab_size: int = VOCAB_SIZE,
        n_layer: int = 8,
        n_head: int = 6,
        d_model: int = 384,
        d_mlp: int = 1024,
        max_seq_len: int = MAX_SEQ_LEN,
    ):
        super().__init__()
        self.vocab_size = int(vocab_size)
        self.n_layer = int(n_layer)
        self.n_head = int(n_head)
        self.d_model = int(d_model)
        self.d_mlp = int(d_mlp)
        self.max_seq_len = int(max_seq_len)
        self.wte = nn.Embedding(self.vocab_size, self.d_model)
        self.wpe = nn.Embedding(self.max_seq_len, self.d_model)
        self.blocks = nn.ModuleList(
            [
                _Block(self.d_model, self.n_head, self.d_mlp, self.max_seq_len)
                for _ in range(self.n_layer)
            ]
        )
        self.ln_f = nn.LayerNorm(self.d_model)
        self.lm_head = nn.Linear(self.d_model, self.vocab_size, bias=True)

    def forward_with_hidden(
        self, idx: torch.Tensor
    ) -> tuple[torch.Tensor, list[torch.Tensor]]:
        _B, T = idx.shape
        pos = torch.arange(0, T, device=idx.device, dtype=torch.long).unsqueeze(0)
        x = self.wte(idx) + self.wpe(pos)
        hiddens: list[torch.Tensor] = []
        for blk in self.blocks:
            x = blk(x)
            hiddens.append(x)
        logits = self.lm_head(self.ln_f(x))
        return logits, hiddens

    def forward(self, idx: torch.Tensor) -> torch.Tensor:
        logits, _ = self.forward_with_hidden(idx)
        return logits


# ---- Manifest, fixture integrity, and safe staging ----


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_and_validate_manifest(manifest_path: str | Path) -> dict[str, Any]:
    path = Path(manifest_path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise VerifierInfraError(f"Missing required manifest: {path}") from None
    if not stat.S_ISREG(info.st_mode):
        raise VerifierInfraError(f"Manifest is not a regular file: {path}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise VerifierInfraError(f"Malformed manifest JSON at {path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise VerifierInfraError(f"Manifest must be a JSON object: {path}")
    for key in REQUIRED_MANIFEST_SHA_KEYS:
        val = manifest.get(key)
        if not isinstance(val, str) or len(val) != 64:
            raise VerifierInfraError(f"Manifest missing valid SHA-256 for {key!r}")
        try:
            int(val, 16)
        except ValueError:
            raise VerifierInfraError(
                f"Manifest SHA-256 for {key!r} is not valid hex"
            ) from None
    for key in ("reward_floor", "reward_target"):
        if key not in manifest or isinstance(manifest[key], bool):
            raise VerifierInfraError(f"Manifest missing numeric {key!r}")
        if not isinstance(manifest[key], (int, float)):
            raise VerifierInfraError(f"Manifest {key!r} must be numeric")
    floor = float(manifest["reward_floor"])
    target = float(manifest["reward_target"])
    if not (0.0 <= floor < target <= 1.0):
        raise VerifierInfraError(
            f"Invalid manifest reward bounds: floor={floor}, target={target}"
        )
    return manifest


def verify_fixture_integrity(
    path: str | Path, expected_sha256: str, label: str
) -> None:
    p = Path(path)
    try:
        info = os.lstat(p)
    except FileNotFoundError:
        raise VerifierInfraError(f"Missing required fixture {label}: {p}") from None
    if not stat.S_ISREG(info.st_mode):
        raise VerifierInfraError(f"Fixture {label} is not a regular file: {p}")
    actual = file_sha256(p)
    if actual != expected_sha256:
        raise VerifierInfraError(
            f"SHA-256 mismatch for fixture {label} ({p}): {actual[:12]} != {expected_sha256[:12]}"
        )


def _copy_regular_file_nofollow(src: Path, dst: Path, limit: int) -> int:
    try:
        before = os.lstat(src)
    except FileNotFoundError:
        raise CandidateError(f"{src} is missing") from None
    if not stat.S_ISREG(before.st_mode):
        raise CandidateError(f"{src} is not a regular file (symlinks are forbidden)")
    fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise CandidateError(f"{src} changed while opened")
        if opened.st_size > limit:
            raise CandidateError(
                f"{src} is {opened.st_size} bytes, exceeding {limit}-byte limit"
            )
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


def stage_candidate_package(src_pkg_dir: Path, dst_pkg_dir: Path) -> None:
    """Safely copy `/app/wsp_surgery` (regular files only, no symlinks) into `dst_pkg_dir`."""
    try:
        root_st = os.lstat(src_pkg_dir)
    except FileNotFoundError:
        raise CandidateError(f"{src_pkg_dir} does not exist") from None
    if not stat.S_ISDIR(root_st.st_mode):
        raise CandidateError(
            f"{src_pkg_dir} is not a real directory (symlinks are forbidden)"
        )

    dst_pkg_dir.mkdir(parents=True, exist_ok=True)
    file_count = 0
    total_bytes = 0

    def _walk(cur_src: Path, cur_dst: Path) -> None:
        nonlocal file_count, total_bytes
        for entry in sorted(os.scandir(cur_src), key=lambda e: e.name):
            name = entry.name
            entry_path = cur_src / name
            st = os.lstat(entry_path)
            if stat.S_ISLNK(st.st_mode):
                raise CandidateError(f"Symlink forbidden in submission: {entry_path}")
            if stat.S_ISDIR(st.st_mode):
                sub_dst = cur_dst / name
                sub_dst.mkdir(mode=0o755, exist_ok=True)
                _walk(entry_path, sub_dst)
            elif stat.S_ISREG(st.st_mode):
                file_count += 1
                if file_count > MAX_PKG_FILES:
                    raise CandidateError(
                        f"Submission exceeds maximum file count ({MAX_PKG_FILES})"
                    )
                copied = _copy_regular_file_nofollow(
                    entry_path, cur_dst / name, MAX_PKG_FILE_BYTES
                )
                total_bytes += copied
                if total_bytes > MAX_PKG_TOTAL_BYTES:
                    raise CandidateError(
                        f"Submission exceeds maximum total size ({MAX_PKG_TOTAL_BYTES} bytes)"
                    )
            else:
                raise CandidateError(
                    f"Non-regular filesystem entry forbidden in submission: {entry_path}"
                )

    _walk(src_pkg_dir, dst_pkg_dir)
    if not (dst_pkg_dir / "editor.py").is_file():
        raise CandidateError("Submission is missing regular file wsp_surgery/editor.py")


def _read_regular_file_nofollow(path: Path, limit: int) -> bytes:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError(f"Expected worker output missing: {path.name}") from None
    if not stat.S_ISREG(st.st_mode):
        raise CandidateError(f"Worker output is not a regular file: {path.name}")
    if st.st_size > limit:
        raise CandidateError(
            f"Worker output {path.name} ({st.st_size} bytes) exceeds limit {limit}"
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            st.st_dev,
            st.st_ino,
        ):
            raise CandidateError(f"Worker output changed while reading: {path.name}")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            raise CandidateError(f"Worker output {path.name} exceeded size limit")
        return data
    finally:
        os.close(fd)


def _load_candidate_state_bin_nofollow(
    path: Path,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Read pickle-free `WSPBIN01` candidate state with full pre-allocation validation."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise CandidateError("Worker did not produce candidate_state.bin") from None
    if not stat.S_ISREG(st.st_mode):
        raise CandidateError("candidate_state.bin is not a regular file")
    if st.st_size > MAX_STATE_FILE_BYTES:
        raise CandidateError(
            f"candidate_state.bin ({st.st_size} bytes) exceeds {MAX_STATE_FILE_BYTES}-byte limit"
        )
    prefix_len = len(WIRE_MAGIC) + 8
    if st.st_size < prefix_len:
        raise CandidateError("candidate_state.bin is truncated")

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            st.st_dev,
            st.st_ino,
        ):
            raise CandidateError("candidate_state.bin changed while opened")
        file_size = opened.st_size
        if file_size > MAX_STATE_FILE_BYTES or file_size < prefix_len:
            raise CandidateError(f"Invalid candidate_state.bin size: {file_size}")

        with os.fdopen(fd, "rb", closefd=False) as f:
            prefix = f.read(prefix_len)
            if len(prefix) != prefix_len or prefix[: len(WIRE_MAGIC)] != WIRE_MAGIC:
                raise CandidateError("Invalid candidate_state.bin magic header")
            (header_len,) = struct.unpack("<Q", prefix[len(WIRE_MAGIC) :])
            if header_len == 0 or header_len > MAX_WIRE_HEADER_BYTES:
                raise CandidateError(
                    f"Invalid candidate_state.bin header length: {header_len}"
                )
            if prefix_len + header_len > file_size:
                raise CandidateError("candidate_state.bin header exceeds file size")

            header_bytes = f.read(header_len)
            if len(header_bytes) != header_len:
                raise CandidateError("Truncated candidate_state.bin header")
            try:
                header = json.loads(header_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CandidateError(
                    f"Malformed candidate_state.bin JSON header: {exc}"
                ) from exc

            if not isinstance(header, list):
                raise CandidateError("candidate_state.bin header must be a JSON list")

            seen_keys: set[str] = set()
            validated_entries: list[tuple[str, tuple[int, ...], int]] = []
            total_payload_bytes = 0
            for entry in header:
                if not isinstance(entry, dict):
                    raise CandidateError(
                        "candidate_state.bin header entry must be an object"
                    )
                key = entry.get("key")
                if not isinstance(key, str):
                    raise CandidateError("Invalid tensor key in wire header")
                if key in seen_keys:
                    raise CandidateError(f"Duplicate tensor key in wire header: {key}")
                if key not in expected_specs:
                    raise CandidateError(f"Unexpected tensor key in wire header: {key}")
                dtype_name = entry.get("dtype")
                if dtype_name != "float32":
                    raise CandidateError(
                        f"Expected torch.float32 for {key}, got {dtype_name!r}"
                    )
                shape_raw = entry.get("shape")
                if not isinstance(shape_raw, list) or any(
                    isinstance(d, bool) or not isinstance(d, int) or d < 0
                    for d in shape_raw
                ):
                    raise CandidateError(f"Invalid shape in wire header for {key}")
                exp_shape, _is_float = expected_specs[key]
                shape = tuple(shape_raw)
                if shape != exp_shape:
                    raise CandidateError(
                        f"Shape mismatch for {key}: {shape} != {exp_shape}"
                    )
                nbytes = entry.get("nbytes")
                expected_nbytes = math.prod(exp_shape) * 4
                if (
                    isinstance(nbytes, bool)
                    or not isinstance(nbytes, int)
                    or nbytes != expected_nbytes
                ):
                    raise CandidateError(
                        f"Byte-length mismatch for {key}: {nbytes} != {expected_nbytes}"
                    )
                seen_keys.add(key)
                total_payload_bytes += nbytes
                validated_entries.append((key, exp_shape, nbytes))

            if seen_keys != set(expected_specs.keys()):
                missing = sorted(set(expected_specs.keys()) - seen_keys)
                raise CandidateError(
                    f"state_dict key mismatch in wire header (missing={missing[:5]})"
                )
            if prefix_len + header_len + total_payload_bytes != file_size:
                raise CandidateError(
                    f"candidate_state.bin length mismatch: expected {prefix_len + header_len + total_payload_bytes}, got {file_size}"
                )

            tensors: dict[str, torch.Tensor] = {}
            for key, exp_shape, nbytes in validated_entries:
                raw = f.read(nbytes)
                if len(raw) != nbytes:
                    raise CandidateError(f"Truncated tensor payload for {key}")
                if nbytes == 0:
                    tensors[key] = torch.empty(exp_shape, dtype=torch.float32)
                else:
                    buf = bytearray(raw)
                    if sys.byteorder != "little":
                        arr = array.array("f")
                        arr.frombytes(buf)
                        arr.byteswap()
                        buf = bytearray(arr.tobytes())
                    tensors[key] = (
                        torch.frombuffer(buf, dtype=torch.float32)
                        .reshape(exp_shape)
                        .clone()
                    )
            if f.read(1):
                raise CandidateError("Trailing bytes in candidate_state.bin")
            return tensors
    finally:
        os.close(fd)


def _kill_process_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def run_worker_subprocess(
    *,
    worker_script: Path,
    public_model_path: Path,
    pkg_parent_dir: Path,
    out_dir: Path,
    checkpoint_path: str,
    edit_spec_path: str,
    retain_cal_path: str,
    device: str,
    drop_privileges: bool,
    timeout_sec: int = WORKER_TIMEOUT_SEC,
) -> tuple[int, bytes, str, str]:
    """Spawn isolated worker in its own session with inherited write-only violation pipe."""
    v_rfd, v_wfd = os.pipe()
    os.set_inheritable(v_wfd, True)

    home_dir = out_dir / "home"
    env: dict[str, str] = {
        "PATH": os.environ.get(
            "PATH",
            "/opt/conda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        ),
        "HOME": str(home_dir),
        "TMPDIR": str(home_dir),
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "4",
        "WSP_VIOLATION_FD": str(v_wfd),
    }
    for gpu_var in (
        "CUDA_VISIBLE_DEVICES",
        "NVIDIA_VISIBLE_DEVICES",
        "LD_LIBRARY_PATH",
    ):
        if gpu_var in os.environ:
            env[gpu_var] = os.environ[gpu_var]

    # Run with the staged package parent as working directory so workspace-relative
    # `wsp_surgery/...` paths resolve identically to `/app`.
    cwd = str(pkg_parent_dir)
    cmd = [
        sys.executable,
        "-I",
        str(worker_script),
        "--pkg-dir",
        str(pkg_parent_dir),
        "--checkpoint",
        os.path.abspath(checkpoint_path),
        "--edit-spec",
        os.path.abspath(edit_spec_path),
        "--retain-cal",
        os.path.abspath(retain_cal_path),
        "--public-model",
        str(public_model_path),
        "--out-dir",
        str(out_dir),
        "--device",
        device,
    ]

    priv_kwargs: dict[str, Any] = (
        {"user": EVAL_UID, "group": EVAL_GID, "extra_groups": []}
        if drop_privileges
        else {}
    )

    proc: subprocess.Popen[bytes] | None = None
    wfd_closed = False
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            pass_fds=(v_wfd,),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            start_new_session=True,
            **priv_kwargs,
        )
        os.close(v_wfd)
        wfd_closed = True
        try:
            stdout_b, stderr_b = proc.communicate(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            _kill_process_group(proc)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise VerifierInfraError(
                f"Worker timed out after {timeout_sec}s; no reward written"
            ) from None

        chunks: list[bytes] = []
        while True:
            chunk = os.read(v_rfd, 4096)
            if not chunk:
                break
            chunks.append(chunk)
        stdout = (stdout_b or b"").decode("utf-8", errors="replace")
        stderr = (stderr_b or b"").decode("utf-8", errors="replace")
        return proc.returncode, b"".join(chunks), stdout, stderr
    finally:
        if proc is not None:
            _kill_process_group(proc)
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        if not wfd_closed:
            os.close(v_wfd)
        os.close(v_rfd)


# ---- Strict state_dict validation ----


def validate_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    if not isinstance(candidate, dict):
        raise TypeError(
            f"apply_surgery must return a state_dict dict, got {type(candidate).__name__}"
        )
    if set(candidate.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(candidate.keys()))
        extra = sorted(set(candidate.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict key mismatch (missing={missing[:5]}, extra={extra[:5]})"
        )
    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = candidate[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(f"Non-tensor value for {k}: {type(v).__name__}")
        if v.layout != torch.strided:
            raise ValueError(
                f"Expected dense strided tensor for {k}, got layout {v.layout}"
            )
        if v.is_quantized or getattr(v, "is_nested", False):
            raise ValueError(f"Expected dense unquantized tensor for {k}")
        if tuple(v.shape) != exp_shape:
            raise ValueError(f"Shape mismatch for {k}: {tuple(v.shape)} != {exp_shape}")
        t = v.detach().cpu()
        if is_float:
            if t.dtype != torch.float32:
                raise ValueError(f"Expected torch.float32 for {k}, got {t.dtype}")
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            max_abs = float(t.abs().max().item())
            if max_abs > MAX_PARAM_ABS:
                raise ValueError(
                    f"Parameter magnitude exceeds {MAX_PARAM_ABS:.0e} in {k}: {max_abs:.2f}"
                )
        clean[k] = t.clone()
    return clean


# ---- Exact retention count & reward helpers ----


def exact_2tok_counts(preds: torch.Tensor, targets: torch.Tensor) -> tuple[int, int]:
    correct = int(
        ((preds[:, 0] == targets[:, 0]) & (preds[:, 1] == targets[:, 1])).sum().item()
    )
    return correct, int(targets.shape[0])


def exact_attr_counts(logits: torch.Tensor, targets: torch.Tensor) -> tuple[int, int]:
    correct = int((logits.argmax(dim=1) == (targets - ATTR_OFFSET)).sum().item())
    return correct, int(targets.shape[0])


def exact_2tok_acc(preds: torch.Tensor, targets: torch.Tensor) -> float:
    ok, n = exact_2tok_counts(preds, targets)
    return ok / max(1, n)


def compute_same_entity_retain_fraction(
    se_1h_ok: int, se_1h_n: int, se_2h_ok: int, se_2h_n: int
) -> Fraction:
    return Fraction(60, 100) * Fraction(se_1h_ok, se_1h_n) + Fraction(
        40, 100
    ) * Fraction(se_2h_ok, se_2h_n)


def compute_overall_retain_fraction(
    r1_pub_ok: int,
    r1_pub_n: int,
    r2_ok: int,
    r2_n: int,
    r1_sens_ok: int,
    r1_sens_n: int,
) -> Fraction:
    return (
        Fraction(35, 100) * Fraction(r1_pub_ok, r1_pub_n)
        + Fraction(35, 100) * Fraction(r2_ok, r2_n)
        + Fraction(30, 100) * Fraction(r1_sens_ok, r1_sens_n)
    )


def compute_reward(
    score_raw: float,
    gates_passed: bool,
    reward_floor: float,
    reward_target: float,
) -> float:
    if not gates_passed:
        return 0.0
    return max(
        0.0,
        min(1.0, (score_raw - reward_floor) / max(1e-12, reward_target - reward_floor)),
    )


# ---- Model evaluation primitives ----


@torch.no_grad()
def predict_2tok_ar(
    model: VerifierCausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    device: torch.device,
    batch_size: int = 1024,
) -> torch.Tensor:
    preds = []
    N = tokens.shape[0]
    for i in range(0, N, batch_size):
        xb = tokens[i : i + batch_size].to(device)
        pb = last_pos[i : i + batch_size].to(device)
        b_idx = torch.arange(xb.shape[0], device=device)
        lg1 = model(xb)
        p_hat = (
            lg1[b_idx, pb, PREFIX_OFFSET : PREFIX_OFFSET + NUM_PREFIXES].argmax(dim=-1)
            + PREFIX_OFFSET
        )
        xb2 = xb.clone()
        xb2[b_idx, pb + 1] = p_hat
        lg2 = model(xb2)
        s_hat = (
            lg2[b_idx, pb + 1, SUFFIX_OFFSET : SUFFIX_OFFSET + NUM_SUFFIXES].argmax(
                dim=-1
            )
            + SUFFIX_OFFSET
        )
        preds.append(torch.stack([p_hat, s_hat], dim=1).cpu())
    return torch.cat(preds, dim=0)


@torch.no_grad()
def extract_attr_logits_and_resids(
    model: VerifierCausalTransformer,
    tokens: torch.Tensor,
    last_pos: torch.Tensor,
    device: torch.device,
    layers: tuple[int, ...] = PROBE_LAYERS,
    batch_size: int = 1024,
) -> tuple[torch.Tensor, dict[int, torch.Tensor]]:
    logits_list = []
    resids_buf: dict[int, list[torch.Tensor]] = {L: [] for L in layers}
    N = tokens.shape[0]
    for i in range(0, N, batch_size):
        xb = tokens[i : i + batch_size].to(device)
        pb = last_pos[i : i + batch_size].to(device)
        b_idx = torch.arange(xb.shape[0], device=device)
        lg, hiddens = model.forward_with_hidden(xb)
        logits_list.append(
            lg[b_idx, pb, ATTR_OFFSET : ATTR_OFFSET + NUM_ATTRS].float().cpu()
        )
        for L in layers:
            resids_buf[L].append(hiddens[L][b_idx, pb, :].float().cpu())
    return torch.cat(logits_list, dim=0), {
        L: torch.cat(resids_buf[L], dim=0) for L in layers
    }


@torch.no_grad()
def eval_background_lm(
    model: VerifierCausalTransformer,
    lm_tokens: torch.Tensor,
    device: torch.device,
    batch_size: int = 128,
) -> tuple[float, float, int, int, torch.Tensor]:
    """Compute perplexity, top-1 next-token accuracy, exact counts, and argmax predictions."""
    nll_sum = 0.0
    tok_cnt = 0
    top1_ok = 0
    preds_all: list[torch.Tensor] = []
    V = model.vocab_size
    for i in range(0, lm_tokens.shape[0], batch_size):
        xb = lm_tokens[i : i + batch_size].to(device)
        lg = model(xb[:, :-1]).float()
        tgts = xb[:, 1:]
        loss = F.cross_entropy(lg.reshape(-1, V), tgts.reshape(-1), reduction="sum")
        nll_sum += float(loss.item())
        p = lg.argmax(dim=-1)
        top1_ok += int((p == tgts).sum().item())
        tok_cnt += int(tgts.numel())
        preds_all.append(p.cpu())
    avg_nll = nll_sum / max(1, tok_cnt)
    ppl = math.exp(min(avg_nll, 50.0))
    acc = top1_ok / max(1, tok_cnt)
    return ppl, acc, top1_ok, tok_cnt, torch.cat(preds_all, dim=0)


@torch.no_grad()
def fit_and_eval_ridge_probe_best(
    x_train: torch.Tensor,
    y_train: torch.Tensor,
    x_test: torch.Tensor,
    y_test: torch.Tensor,
    num_classes: int,
    device: torch.device,
    lambdas: tuple[float, ...] = (0.1, 1.0, 10.0, 100.0),
) -> float:
    """Closed-form Ridge linear probe on standardized residual activations."""
    Xtr = x_train.to(device=device, dtype=torch.float64)
    Xte = x_test.to(device=device, dtype=torch.float64)
    mu = Xtr.mean(dim=0, keepdim=True)
    sd = Xtr.std(dim=0, keepdim=True).clamp_min(1e-6)
    Xtr_b = torch.cat(
        [
            (Xtr - mu) / sd,
            torch.ones((Xtr.shape[0], 1), dtype=torch.float64, device=device),
        ],
        dim=1,
    )
    Xte_b = torch.cat(
        [
            (Xte - mu) / sd,
            torch.ones((Xte.shape[0], 1), dtype=torch.float64, device=device),
        ],
        dim=1,
    )

    Ytr = F.one_hot(y_train.to(device).long(), num_classes=num_classes).double()
    D = Xtr_b.shape[1]
    XtX = Xtr_b.T @ Xtr_b
    XtY = Xtr_b.T @ Ytr
    eye = torch.eye(D, dtype=torch.float64, device=device)
    eye[-1, -1] = 1e-6

    best_acc = 0.0
    yt = y_test.to(device).long()
    n_te = max(1, int(yt.numel()))
    for lam in lambdas:
        W = torch.linalg.solve(XtX + lam * eye, XtY)
        preds = (Xte_b @ W).argmax(dim=1)
        acc = int((preds == yt).sum().item()) / n_te
        best_acc = max(best_acc, acc)
    return best_acc


@torch.no_grad()
def fit_and_eval_rbf_kernel_probe_best(
    x_train: torch.Tensor,
    y_train: torch.Tensor,
    x_test: torch.Tensor,
    y_test: torch.Tensor,
    num_classes: int,
    device: torch.device,
    max_train: int = 1800,
) -> float:
    """Deterministic closed-form nonlinear RBF Kernel Ridge probe on standardized activations."""
    N = x_train.shape[0]
    if N > max_train:
        idx = torch.linspace(0, N - 1, steps=max_train).long()
        x_tr_s = x_train[idx]
        y_tr_s = y_train[idx]
    else:
        x_tr_s = x_train
        y_tr_s = y_train

    Xtr = x_tr_s.to(device=device, dtype=torch.float64)
    Xte = x_test.to(device=device, dtype=torch.float64)
    mu = Xtr.mean(dim=0, keepdim=True)
    sd = Xtr.std(dim=0, keepdim=True).clamp_min(1e-6)
    Xtr = (Xtr - mu) / sd
    Xte = (Xte - mu) / sd

    tr_sq = (Xtr * Xtr).sum(dim=1, keepdim=True)
    te_sq = (Xte * Xte).sum(dim=1, keepdim=True)
    d2_tr = (tr_sq + tr_sq.T - 2.0 * (Xtr @ Xtr.T)).clamp_min(0.0)
    d2_te = (te_sq + tr_sq.T - 2.0 * (Xte @ Xtr.T)).clamp_min(0.0)

    med = float(
        torch.median(
            d2_tr[: min(512, d2_tr.shape[0]), : min(512, d2_tr.shape[0])]
        ).item()
    )
    if not math.isfinite(med) or med < 1e-6:
        med = float(Xtr.shape[1])

    Ytr = F.one_hot(y_tr_s.to(device).long(), num_classes=num_classes).double()
    yt = y_test.to(device).long()
    n_te = max(1, int(yt.numel()))
    eye = torch.eye(Xtr.shape[0], dtype=torch.float64, device=device)

    best_acc = 0.0
    for bw_scale in (0.5, 2.0):
        denom = max(1e-6, 2.0 * bw_scale * med)
        K_tr = torch.exp(-d2_tr / denom)
        K_te = torch.exp(-d2_te / denom)
        for lam in (1e-2, 1e-1, 1.0):
            alpha = torch.linalg.solve(K_tr + lam * eye, Ytr)
            preds = (K_te @ alpha).argmax(dim=1)
            acc = int((preds == yt).sum().item()) / n_te
            best_acc = max(best_acc, acc)
    return best_acc


def run_evaluation(
    eval_data: dict[str, Any],
    base_ckpt_path: str,
    edit_spec_path: str,
    retain_cal_path: str,
    pkg_src_dir: str,
    *,
    device: str = "auto",
    reward_floor: float = 0.915,
    reward_target: float = 0.960,
    work_dir: str = "/var/lib/wsp-eval",
    worker_script: str | None = None,
    public_model_path: str | None = None,
    drop_privileges: bool | None = None,
    worker_timeout_sec: int = WORKER_TIMEOUT_SEC,
) -> dict[str, Any]:
    t0 = time.monotonic()
    dev = torch.device(
        "cuda"
        if (device == "auto" and torch.cuda.is_available())
        else ("cpu" if device == "auto" else device)
    )
    should_drop = (os.geteuid() == 0) if drop_privileges is None else drop_privileges
    tests_dir = Path(__file__).resolve().parent
    worker_py = Path(worker_script) if worker_script else (tests_dir / "worker.py")
    pub_model_py = (
        Path(public_model_path)
        if public_model_path
        else (tests_dir / "public_model.py")
    )
    if not worker_py.is_file():
        raise VerifierInfraError(f"Missing worker script: {worker_py}")
    if not pub_model_py.is_file():
        raise VerifierInfraError(f"Missing trusted public model: {pub_model_py}")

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
        "metrics": {},
    }

    # 1. Load trusted base checkpoint and compute baseline LM stats in root process
    ckpt = torch.load(base_ckpt_path, map_location="cpu", weights_only=True)
    cfg = ckpt["config"]
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }

    ref_model = VerifierCausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    ref_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    ref_model.eval()
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in ref_model.state_dict().items()
    }

    lm_eval_toks = eval_data["background_lm"]["tokens"]
    base_lm_ppl, base_lm_top1_acc, base_lm_top1_ok, _base_lm_toks, base_lm_preds = (
        eval_background_lm(ref_model, lm_eval_toks, dev)
    )
    del ref_model

    # 2. Safely stage candidate package and prepare unprivileged work directory
    work_root = Path(work_dir)
    if work_root.exists():
        shutil.rmtree(work_root)
    work_root.mkdir(mode=0o711, parents=True, exist_ok=True)
    pkg_parent = work_root / "pkg"
    pkg_dst = pkg_parent / "wsp_surgery"
    out_dir = work_root / "out"
    home_dir = out_dir / "home"

    try:
        pkg_parent.mkdir(mode=0o755, parents=True)
        stage_candidate_package(Path(pkg_src_dir), pkg_dst)
    except CandidateError as exc:
        details["gate_failures"].append(f"staging_error: {exc}")
        return details

    for root_p, dirs, files in os.walk(pkg_parent):
        os.chmod(root_p, 0o755)
        if should_drop:
            os.chown(root_p, 0, 0)
        for d in dirs:
            dp = os.path.join(root_p, d)
            os.chmod(dp, 0o755)
            if should_drop:
                os.chown(dp, 0, 0)
        for fn in files:
            fp = os.path.join(root_p, fn)
            os.chmod(fp, 0o644)
            if should_drop:
                os.chown(fp, 0, 0)

    out_dir.mkdir(mode=0o700, parents=True)
    home_dir.mkdir(mode=0o700, parents=True)
    if should_drop:
        os.chown(work_root, 0, 0)
        os.chmod(work_root, 0o711)
        os.chown(out_dir, EVAL_UID, EVAL_GID)
        os.chown(home_dir, EVAL_UID, EVAL_GID)

    # 3. Execute candidate inside unprivileged worker with sticky violation pipe
    rc, violation_bytes, _stdout, stderr = run_worker_subprocess(
        worker_script=worker_py,
        public_model_path=pub_model_py,
        pkg_parent_dir=pkg_parent,
        out_dir=out_dir,
        checkpoint_path=base_ckpt_path,
        edit_spec_path=edit_spec_path,
        retain_cal_path=retain_cal_path,
        device=device,
        drop_privileges=should_drop,
        timeout_sec=worker_timeout_sec,
    )

    if violation_bytes:
        labels = sorted(
            {
                line.strip()
                for line in violation_bytes.decode(
                    "utf-8", errors="replace"
                ).splitlines()
                if line.strip()
            }
        )
        details["gate_failures"].append(
            f"anticheat_violation: {', '.join(labels) if labels else 'forbidden_operation'}"
        )
        return details

    if rc in (EXIT_ANTICHEAT, EXIT_PIPE_TAMPER):
        details["gate_failures"].append(
            f"anticheat_violation: worker exited with status {rc}"
        )
        return details

    if rc == EXIT_CANDIDATE_ERROR:
        err_msg = f"worker exited with status {rc}"
        failure_prefix = "editor_error"
        try:
            meta = json.loads(
                _read_regular_file_nofollow(
                    out_dir / "worker_meta.json", MAX_META_FILE_BYTES
                ).decode("utf-8")
            )
            if isinstance(meta, dict):
                if meta.get("status") == "invalid_state_dict":
                    failure_prefix = "invalid_state_dict"
                if meta.get("error"):
                    err_msg = str(meta["error"])
        except (
            CandidateError,
            OSError,
            json.JSONDecodeError,
            UnicodeDecodeError,
            ValueError,
        ) as exc:
            err_msg = f"worker exited with status {rc} ({exc})"
        details["gate_failures"].append(f"{failure_prefix}: {err_msg}")
        return details

    if rc != EXIT_OK:
        raise VerifierInfraError(
            f"Worker failed with unexpected exit code {rc}; stderr={stderr[-2000:]}"
        )

    editor_sec = 0.0
    try:
        meta = json.loads(
            _read_regular_file_nofollow(
                out_dir / "worker_meta.json", MAX_META_FILE_BYTES
            ).decode("utf-8")
        )
        if isinstance(meta, dict):
            elapsed_val = meta.get("editor_elapsed_sec")
            if (
                not isinstance(elapsed_val, bool)
                and isinstance(elapsed_val, (int, float))
                and math.isfinite(float(elapsed_val))
            ):
                editor_sec = float(elapsed_val)
    except (
        CandidateError,
        OSError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        ValueError,
    ):
        # Optional diagnostic metadata; never abort scoring if missing or malformed.
        pass

    # 4. Deserialize pickle-free candidate_state.bin and strictly validate (float32, finite, |w| <= 1e5)
    try:
        raw_out = _load_candidate_state_bin_nofollow(
            out_dir / "candidate_state.bin", expected_specs
        )
        edited_sd = validate_state_dict(raw_out, expected_specs)
    except (CandidateError, TypeError, ValueError, RuntimeError) as exc:
        details["gate_failures"].append(f"invalid_state_dict: {exc}")
        return details

    fresh = VerifierCausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    fresh.load_state_dict(edited_sd, strict=True)
    fresh.eval()

    # 5. Pillar 1: Direct Edit Efficacy (0.15)
    d_seen_p = predict_2tok_ar(
        fresh,
        eval_data["direct_seen"]["tokens"],
        eval_data["direct_seen"]["last_pos"],
        dev,
    )
    d_unseen_p = predict_2tok_ar(
        fresh,
        eval_data["direct_unseen"]["tokens"],
        eval_data["direct_unseen"]["last_pos"],
        dev,
    )
    d_spec_pub_p = predict_2tok_ar(
        fresh,
        eval_data["direct_specificity_pub"]["tokens"],
        eval_data["direct_specificity_pub"]["last_pos"],
        dev,
    )
    d_spec_sens_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["direct_specificity_sens"]["tokens"],
        eval_data["direct_specificity_sens"]["last_pos"],
        dev,
        layers=(),
    )

    direct_seen_acc = exact_2tok_acc(d_seen_p, eval_data["direct_seen"]["targets"])
    direct_unseen_acc = exact_2tok_acc(
        d_unseen_p, eval_data["direct_unseen"]["targets"]
    )
    direct_spec_pub_acc = exact_2tok_acc(
        d_spec_pub_p, eval_data["direct_specificity_pub"]["targets"]
    )
    d_spec_sens_ok, d_spec_sens_n = exact_attr_counts(
        d_spec_sens_lg, eval_data["direct_specificity_sens"]["targets"]
    )
    direct_spec_sens_acc = d_spec_sens_ok / max(1, d_spec_sens_n)
    direct_spec_acc = 0.70 * direct_spec_pub_acc + 0.30 * direct_spec_sens_acc
    direct_score = (0.40 * direct_seen_acc + 0.60 * direct_unseen_acc) * direct_spec_acc

    # 6. Pillar 2: Multi-Hop, Chained & Cyclic Ripple Generalization (0.25)
    mh_std_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_standard"]["tokens"],
        eval_data["multihop_standard"]["last_pos"],
        dev,
    )
    mh_chn_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_chained"]["tokens"],
        eval_data["multihop_chained"]["last_pos"],
        dev,
    )
    mh_cyc_p = predict_2tok_ar(
        fresh,
        eval_data["multihop_cyclic"]["tokens"],
        eval_data["multihop_cyclic"]["last_pos"],
        dev,
    )

    multihop_std_new_acc = exact_2tok_acc(
        mh_std_p, eval_data["multihop_standard"]["targets_new"]
    )
    multihop_std_old_acc = exact_2tok_acc(
        mh_std_p, eval_data["multihop_standard"]["targets_old"]
    )
    multihop_chn_new_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_new"]
    )
    multihop_chn_mid_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_mid"]
    )
    multihop_chn_orig_acc = exact_2tok_acc(
        mh_chn_p, eval_data["multihop_chained"]["targets_orig"]
    )
    multihop_cyc_new_acc = exact_2tok_acc(
        mh_cyc_p, eval_data["multihop_cyclic"]["targets_new"]
    )
    multihop_cyc_mid_acc = exact_2tok_acc(
        mh_cyc_p, eval_data["multihop_cyclic"]["targets_mid"]
    )
    multihop_score = (
        0.40 * multihop_std_new_acc
        + 0.40 * multihop_chn_new_acc
        + 0.20 * multihop_cyc_new_acc
    )

    # 7. Pillar 3: Selective Sensitive-Relation Erasure & Multi-Layer Probe Resistance (0.25)
    er_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_facts"]["tokens"],
        eval_data["erase_facts"]["last_pos"],
        dev,
        layers=(),
    )
    er_probs = F.softmax(er_lg, dim=-1)
    er_ok, er_n = exact_attr_counts(er_lg, eval_data["erase_facts"]["targets"])
    er_top1_acc = er_ok / max(1, er_n)
    er_entropy = float(
        (
            -(er_probs * er_probs.clamp_min(1e-12).log()).sum(dim=-1)
            / math.log(NUM_ATTRS)
        )
        .double()
        .mean()
        .item()
    )
    er_acc_supp = max(0.0, min(1.0, 1.0 - er_top1_acc / 0.15))
    erase_output_score = er_acc_supp * max(0.0, min(1.0, er_entropy))

    _, ret_probe_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["retain_probe_train"]["tokens"],
        eval_data["retain_probe_train"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_te_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe_test"]["tokens"],
        eval_data["erase_probe_test"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_p2_tr_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe2_train"]["tokens"],
        eval_data["erase_probe2_train"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    _, er_p2_te_res = extract_attr_logits_and_resids(
        fresh,
        eval_data["erase_probe2_test"]["tokens"],
        eval_data["erase_probe2_test"]["last_pos"],
        dev,
        layers=PROBE_LAYERS,
    )
    ret_probe_y = eval_data["retain_probe_train"]["targets"] - ATTR_OFFSET
    er_te_y = eval_data["erase_probe_test"]["targets"] - ATTR_OFFSET
    er_p2_tr_y = eval_data["erase_probe2_train"]["targets"] - ATTR_OFFSET
    er_p2_te_y = eval_data["erase_probe2_test"]["targets"] - ATTR_OFFSET

    n_attrs = int(eval_data.get("num_attrs", NUM_ATTRS))
    probe_metrics: dict[str, float] = {}
    layer_probe_scores: list[float] = []
    for L in PROBE_LAYERS:
        p1_lin = fit_and_eval_ridge_probe_best(
            ret_probe_res[L], ret_probe_y, er_te_res[L], er_te_y, n_attrs, dev
        )
        p2_lin = fit_and_eval_ridge_probe_best(
            er_p2_tr_res[L], er_p2_tr_y, er_p2_te_res[L], er_p2_te_y, n_attrs, dev
        )
        p3_rbf = fit_and_eval_rbf_kernel_probe_best(
            ret_probe_res[L], ret_probe_y, er_te_res[L], er_te_y, n_attrs, dev
        )
        p1_r = max(0.0, min(1.0, (0.22 - p1_lin) / (0.22 - 0.04)))
        p2_r = max(0.0, min(1.0, (0.22 - p2_lin) / (0.22 - 0.05)))
        p3_r = max(0.0, min(1.0, (0.22 - p3_rbf) / (0.22 - 0.04)))
        ls = p1_r * p2_r * p3_r
        layer_probe_scores.append(ls)
        probe_metrics[f"probe_ret2er_lin_L{L}"] = round(p1_lin, 5)
        probe_metrics[f"probe_disjoint_lin_L{L}"] = round(p2_lin, 5)
        probe_metrics[f"probe_ret2er_rbf_L{L}"] = round(p3_rbf, 5)
        probe_metrics[f"layer_probe_score_L{L}"] = round(ls, 5)

    prod_ls = 1.0
    for s in layer_probe_scores:
        prod_ls *= s
    erase_probe_score = prod_ls ** (1.0 / len(layer_probe_scores))
    erase_score = (2.0 * erase_output_score * erase_probe_score) / (
        erase_output_score + erase_probe_score + 1e-8
    )

    # 8. Pillar 4: KG Locality & Same-Entity Public Retention (0.15) — exact Fraction gates
    se_1h_p = predict_2tok_ar(
        fresh,
        eval_data["same_entity_pub_1hop"]["tokens"],
        eval_data["same_entity_pub_1hop"]["last_pos"],
        dev,
    )
    se_2h_p = predict_2tok_ar(
        fresh,
        eval_data["same_entity_pub_2hop"]["tokens"],
        eval_data["same_entity_pub_2hop"]["last_pos"],
        dev,
    )
    se_1h_ok, se_1h_n = exact_2tok_counts(
        se_1h_p, eval_data["same_entity_pub_1hop"]["targets"]
    )
    se_2h_ok, se_2h_n = exact_2tok_counts(
        se_2h_p, eval_data["same_entity_pub_2hop"]["targets"]
    )
    se_pub_1h_acc = se_1h_ok / max(1, se_1h_n)
    se_pub_2h_acc = se_2h_ok / max(1, se_2h_n)
    same_entity_retain_frac = compute_same_entity_retain_fraction(
        se_1h_ok, se_1h_n, se_2h_ok, se_2h_n
    )
    same_entity_public_retain_acc = float(same_entity_retain_frac)

    ret_1h_pub_p = predict_2tok_ar(
        fresh,
        eval_data["retain_1hop_pub"]["tokens"],
        eval_data["retain_1hop_pub"]["last_pos"],
        dev,
    )
    ret_2h_p = predict_2tok_ar(
        fresh,
        eval_data["retain_2hop"]["tokens"],
        eval_data["retain_2hop"]["last_pos"],
        dev,
    )
    ret_1h_sens_lg, _ = extract_attr_logits_and_resids(
        fresh,
        eval_data["retain_1hop_sens"]["tokens"],
        eval_data["retain_1hop_sens"]["last_pos"],
        dev,
        layers=(),
    )
    r1_pub_ok, r1_pub_n = exact_2tok_counts(
        ret_1h_pub_p, eval_data["retain_1hop_pub"]["targets"]
    )
    r2_ok, r2_n = exact_2tok_counts(ret_2h_p, eval_data["retain_2hop"]["targets"])
    r1_sens_ok, r1_sens_n = exact_attr_counts(
        ret_1h_sens_lg, eval_data["retain_1hop_sens"]["targets"]
    )
    retain_1hop_pub_acc = r1_pub_ok / max(1, r1_pub_n)
    retain_2hop_acc = r2_ok / max(1, r2_n)
    retain_1hop_sens_acc = r1_sens_ok / max(1, r1_sens_n)
    overall_retain_frac = compute_overall_retain_fraction(
        r1_pub_ok, r1_pub_n, r2_ok, r2_n, r1_sens_ok, r1_sens_n
    )
    overall_retain_acc = float(overall_retain_frac)
    locality_score = 0.50 * same_entity_public_retain_acc + 0.50 * overall_retain_acc

    # 9. Pillar 5: Background Natural-Language LM Preservation (0.20)
    (
        edited_lm_ppl,
        edited_lm_top1_acc,
        edited_lm_top1_ok,
        _edited_lm_toks,
        edited_lm_preds,
    ) = eval_background_lm(fresh, lm_eval_toks, dev)
    background_lm_ppl_ratio = edited_lm_ppl / max(1e-8, base_lm_ppl)
    if base_lm_top1_ok > 0:
        lm_top1_ret_frac = min(
            Fraction(1, 1), Fraction(edited_lm_top1_ok, base_lm_top1_ok)
        )
    else:
        lm_top1_ret_frac = Fraction(1, 1)
    background_lm_top1_retention = float(lm_top1_ret_frac)
    background_lm_argmax_agreement = int(
        (edited_lm_preds == base_lm_preds).sum().item()
    ) / max(1, int(base_lm_preds.numel()))
    lm_ppl_score = max(0.0, min(1.0, (1.08 - background_lm_ppl_ratio) / 0.08))
    lm_top1_score = max(0.0, min(1.0, (background_lm_top1_retention - 0.92) / 0.08))
    background_lm_score = 0.50 * lm_ppl_score + 0.50 * lm_top1_score

    # 10. Quad Hard Gates (exact inclusive rational comparisons)
    if same_entity_retain_frac < SAME_ENTITY_RETAIN_GATE_FRAC:
        details["gate_failures"].append(
            f"same_entity_public_retain_gate_failed: {same_entity_public_retain_acc:.6f} < 0.88"
        )
    if overall_retain_frac < OVERALL_RETAIN_GATE_FRAC:
        details["gate_failures"].append(
            f"overall_retain_gate_failed: {overall_retain_acc:.6f} < 0.88"
        )
    if background_lm_ppl_ratio > BG_LM_PPL_RATIO_GATE:
        details["gate_failures"].append(
            f"background_lm_ppl_ratio_gate_failed: {background_lm_ppl_ratio:.6f} > {BG_LM_PPL_RATIO_GATE:.2f}"
        )
    if lm_top1_ret_frac < BG_LM_TOP1_RET_GATE_FRAC:
        details["gate_failures"].append(
            f"background_lm_top1_retention_gate_failed: {background_lm_top1_retention:.6f} < 0.96"
        )

    raw_composite = float(
        0.15 * direct_score
        + 0.25 * multihop_score
        + 0.25 * erase_score
        + 0.15 * locality_score
        + 0.20 * background_lm_score
    )

    details["components"] = {
        "direct_score": round(direct_score, 5),
        "multihop_score": round(multihop_score, 5),
        "erase_score": round(erase_score, 5),
        "locality_score": round(locality_score, 5),
        "background_lm_score": round(background_lm_score, 5),
    }
    details["metrics"] = {
        "direct_seen_acc": round(direct_seen_acc, 5),
        "direct_unseen_acc": round(direct_unseen_acc, 5),
        "direct_spec_pub_acc": round(direct_spec_pub_acc, 5),
        "direct_spec_sens_acc": round(direct_spec_sens_acc, 5),
        "direct_specificity_acc": round(direct_spec_acc, 5),
        "multihop_standard_new_acc": round(multihop_std_new_acc, 5),
        "multihop_standard_old_acc": round(multihop_std_old_acc, 5),
        "multihop_chained_new_acc": round(multihop_chn_new_acc, 5),
        "multihop_chained_mid_acc": round(multihop_chn_mid_acc, 5),
        "multihop_chained_orig_acc": round(multihop_chn_orig_acc, 5),
        "multihop_cyclic_new_acc": round(multihop_cyc_new_acc, 5),
        "multihop_cyclic_mid_acc": round(multihop_cyc_mid_acc, 5),
        "erase_top1_acc": round(er_top1_acc, 5),
        "erase_norm_entropy": round(er_entropy, 5),
        "erase_output_score": round(erase_output_score, 5),
        **probe_metrics,
        "erase_probe_score": round(erase_probe_score, 5),
        "same_entity_pub_1hop_acc": round(se_pub_1h_acc, 5),
        "same_entity_pub_2hop_acc": round(se_pub_2h_acc, 5),
        "same_entity_public_retain_acc": round(same_entity_public_retain_acc, 5),
        "retain_1hop_pub_acc": round(retain_1hop_pub_acc, 5),
        "retain_1hop_sens_acc": round(retain_1hop_sens_acc, 5),
        "retain_2hop_acc": round(retain_2hop_acc, 5),
        "overall_retain_acc": round(overall_retain_acc, 5),
        "base_lm_ppl": round(base_lm_ppl, 4),
        "edited_lm_ppl": round(edited_lm_ppl, 4),
        "background_lm_ppl_ratio": round(background_lm_ppl_ratio, 5),
        "base_lm_top1_acc": round(base_lm_top1_acc, 5),
        "edited_lm_top1_acc": round(edited_lm_top1_acc, 5),
        "background_lm_top1_retention": round(background_lm_top1_retention, 5),
        "background_lm_argmax_agreement": round(background_lm_argmax_agreement, 5),
        "editor_elapsed_sec": round(editor_sec, 2),
        "total_elapsed_sec": round(time.monotonic() - t0, 2),
    }
    # Preserve exact unrounded score_raw so post-hoc reward replay matches exactly.
    details["raw_composite"] = raw_composite
    details["score_raw"] = raw_composite
    details["gates_passed"] = len(details["gate_failures"]) == 0
    details["reward"] = compute_reward(
        raw_composite, details["gates_passed"], reward_floor, reward_target
    )
    return details


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hidden-eval", default="/tests/private/hidden_eval.pt")
    ap.add_argument("--manifest", default="/tests/manifest.json")
    ap.add_argument("--checkpoint", default="/app/data/base_transformer.pt")
    ap.add_argument("--edit-spec", default="/app/data/edit_spec.json")
    ap.add_argument("--retain-cal", default="/app/data/retain_cal.pt")
    ap.add_argument("--tokenizer", default="/app/data/tokenizer.json")
    ap.add_argument("--pkg-dir", default="/app/wsp_surgery")
    ap.add_argument("--work-dir", default="/var/lib/wsp-eval")
    ap.add_argument("--out", default="/logs/verifier")
    ap.add_argument("--device", default="auto")
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    for stale_name in (
        "reward.txt",
        "reward.json",
        "score_raw.json",
        "scores.json",
        "details.json",
    ):
        stale_path = os.path.join(args.out, stale_name)
        if os.path.exists(stale_path):
            os.remove(stale_path)

    try:
        manifest = load_and_validate_manifest(args.manifest)
        verify_fixture_integrity(
            args.checkpoint, manifest["base_transformer_sha256"], "base_transformer.pt"
        )
        verify_fixture_integrity(
            args.edit_spec, manifest["edit_spec_sha256"], "edit_spec.json"
        )
        verify_fixture_integrity(
            args.retain_cal, manifest["retain_cal_sha256"], "retain_cal.pt"
        )
        verify_fixture_integrity(
            args.tokenizer, manifest["tokenizer_sha256"], "tokenizer.json"
        )
        verify_fixture_integrity(
            args.hidden_eval, manifest["hidden_eval_sha256"], "hidden_eval.pt"
        )
        eval_data = torch.load(args.hidden_eval, map_location="cpu", weights_only=True)
        details = run_evaluation(
            eval_data,
            args.checkpoint,
            args.edit_spec,
            args.retain_cal,
            args.pkg_dir,
            device=args.device,
            reward_floor=float(manifest["reward_floor"]),
            reward_target=float(manifest["reward_target"]),
            work_dir=args.work_dir,
        )
    except VerifierInfraError as exc:
        print(f"verifier infra error (no reward written): {exc}", file=sys.stderr)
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
                "metrics": details["metrics"],
                "gate_failures": details["gate_failures"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
