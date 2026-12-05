"""Unprivileged worker subprocess that imports and runs candidate `wsp_surgery.editor`.

Security & contract properties:
  1. Runs under unprivileged uid `evaluser` (61873) with no read access to `/tests/private`,
     `/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`.
  2. Latches every forbidden autograd / optimizer / process-spawning call onto an inherited
     write-only kernel pipe (`WSP_VIOLATION_FD`) BEFORE raising `AntiCheatViolation`, so even
     a swallowed `try/except` in candidate code cannot hide a violation from the root supervisor.
     The guard stays active through plain tensor materialization so dict/tensor subclasses
     cannot run forbidden code during `.items()` or tensor access.
  3. Pre-registers trusted `/tests/public_model.py` as `sys.modules["wsp_surgery.model"]` so
     `apply_surgery` receives an instance of the exact documented `wsp_surgery.model.CausalTransformer`.
  4. Imports `wsp_surgery.editor` via standard `importlib.import_module` (registered in `sys.modules`),
     supporting postponed annotations (`from __future__ import annotations`) and `@dataclass`.
  5. Validates exact keys, shapes, and dense strided `torch.float32`, copies tensors into
     compact independent CPU storage (`.detach().cpu().contiguous().clone()`), and writes a
     pickle-free raw binary file `<out_dir>/candidate_state.bin` (`WSPBIN01`).
  6. Distinguishes runtime infrastructure failures (CUDA/device-loss, OOM, hardware I/O errors)
     from candidate bugs so the root supervisor reports no reward on infra failures.
"""

from __future__ import annotations

import argparse
import array
import copy
import errno
import fcntl
import importlib
import importlib.util
import json
import multiprocessing
import os
import struct
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import torch

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2
EXIT_ANTICHEAT = 3
EXIT_PIPE_TAMPER = 99

WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20

_INFRA_ERRNOS = frozenset(
    {
        errno.EIO,
        errno.ENOSPC,
        errno.ENOMEM,
        errno.ENODEV,
        errno.EROFS,
        errno.ESTALE,
        errno.EDQUOT,
    }
)

_INFRA_RUNTIME_MARKERS = (
    "cuda error:",
    "cuda driver",
    "cuda runtime error",
    "cuda out of memory",
    "cublas_status_alloc_failed",
    "cublas_status_internal_error",
    "cublas_status_not_initialized",
    "cudnn_status_alloc_failed",
    "cudnn_status_internal_error",
    "cudnn_status_not_initialized",
    "hip error",
    "device is lost",
    "gpu is lost",
    "fallen off the bus",
    "no cuda-capable device",
    "all cuda-capable devices are busy or unavailable",
    "uncorrectable ecc",
    "driver shutting down",
    "context is destroyed",
    "nccl",
)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on autograd, optimizer, or subprocess violations."""


class CandidateStateDictError(ValueError):
    """Raised when candidate return value violates the state_dict contract."""


def _is_infra_exception(exc: BaseException) -> bool:
    """Return True if `exc` represents a runtime hardware/CUDA/OOM/I/O infra failure."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, MemoryError):
            return True
        oom_cls = getattr(torch, "OutOfMemoryError", None)
        if oom_cls is not None and isinstance(cur, oom_cls):
            return True
        cuda_oom_cls = getattr(torch.cuda, "OutOfMemoryError", None)
        if cuda_oom_cls is not None and isinstance(cur, cuda_oom_cls):
            return True
        accel_err_cls = getattr(torch, "AcceleratorError", None)
        if accel_err_cls is not None and isinstance(cur, accel_err_cls):
            return True
        if isinstance(cur, OSError) and cur.errno in _INFRA_ERRNOS:
            return True
        if isinstance(cur, RuntimeError):
            msg = str(cur).lower()
            if "device-side assert" not in msg and any(
                marker in msg for marker in _INFRA_RUNTIME_MARKERS
            ):
                return True
        cur = cur.__cause__
    return False


def _claim_violation_fd() -> int:
    raw = os.environ.pop("WSP_VIOLATION_FD", None)
    if raw is None:
        raise RuntimeError("Missing required WSP_VIOLATION_FD environment variable")
    orig_fd = int(raw)
    hidden_fd = fcntl.fcntl(orig_fd, fcntl.F_DUPFD_CLOEXEC, 137)
    os.close(orig_fd)
    flags = fcntl.fcntl(hidden_fd, fcntl.F_GETFL)
    fcntl.fcntl(hidden_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
    return hidden_fd


def _load_trusted_public_model(public_model_path: str) -> Any:
    spec = importlib.util.spec_from_file_location(
        "wsp_surgery.model", public_model_path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load public model from {public_model_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wsp_surgery.model"] = mod
    spec.loader.exec_module(mod)
    return mod


@contextmanager
def enforce_sticky_sandbox(violation_fd: int) -> Iterator[None]:
    """Block PyTorch autograd/optimizer/func-grad and process spawning with sticky pipe latching."""
    orig_os_write = os.write
    orig_os_exit = os._exit

    def _latch(label: str) -> None:
        payload = f"{label}\n".encode("utf-8", errors="replace")
        try:
            orig_os_write(violation_fd, payload)
        except BlockingIOError:
            # Pipe buffer already holds earlier violation bytes.
            pass
        except OSError:
            # Violation FD was closed or tampered with; terminate uncatchably.
            orig_os_exit(EXIT_PIPE_TAMPER)

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            _latch(label)
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient sandbox: {label}"
            )

        return _fn

    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_mp = multiprocessing.Process

    optional_os_origs: dict[str, Any] = {}
    for os_fn in ("popen", "fork", "posix_spawn", "posix_spawnp"):
        if hasattr(os, os_fn):
            optional_os_origs[os_fn] = getattr(os, os_fn)

    func_origs: dict[str, Any] = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    eg_base: type[Any] = orig_eg if isinstance(orig_eg, type) else object

    class _BlockedCtx(eg_base):  # type: ignore[misc,valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            _latch("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    popen_base: type[Any] = orig_popen if isinstance(orig_popen, type) else object

    class _BlockedPopen(popen_base):  # type: ignore[misc,valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            _latch("subprocess.Popen")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient sandbox: subprocess.Popen"
            )

    mp_base: type[Any] = orig_mp if isinstance(orig_mp, type) else object

    class _BlockedProcess(mp_base):  # type: ignore[misc,valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            _latch("multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient sandbox: multiprocessing.Process"
            )

    def _guarded_set_grad(mode: bool) -> Any:
        if mode:
            _latch("torch.set_grad_enabled(True)")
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
    subprocess.Popen = _BlockedPopen
    os.system = _forbid("os.system")
    multiprocessing.Process = _BlockedProcess
    for os_fn in optional_os_origs:
        setattr(os, os_fn, _forbid(f"os.{os_fn}"))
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
        for os_fn, orig_fn in optional_os_origs.items():
            setattr(os, os_fn, orig_fn)
        for fn_name, fn_orig in func_origs.items():
            setattr(torch.func, fn_name, fn_orig)
        orig_sg(prev)


def _materialize_compact_state_dict(
    raw_out: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Validate candidate state_dict and copy tensors into compact independent CPU storage."""
    if not isinstance(raw_out, dict):
        raise CandidateStateDictError(
            f"apply_surgery must return a state_dict dict, got {type(raw_out).__name__}"
        )

    materialized: dict[str, Any] = {}
    for k, v in raw_out.items():
        if not isinstance(k, str):
            raise CandidateStateDictError(
                f"Non-string key in returned state_dict: {type(k).__name__}"
            )
        if k in materialized:
            raise CandidateStateDictError(f"Duplicate key in returned state_dict: {k}")
        materialized[k] = v

    if set(materialized.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(materialized.keys()))
        extra = sorted(set(materialized.keys()) - set(expected_specs.keys()))
        raise CandidateStateDictError(
            f"state_dict key mismatch (missing={missing[:5]}, extra={extra[:5]})"
        )

    compact: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = materialized[k]
        if not isinstance(v, torch.Tensor):
            raise CandidateStateDictError(
                f"Non-tensor value for {k}: {type(v).__name__}"
            )
        if v.layout != torch.strided:
            raise CandidateStateDictError(
                f"Expected dense strided tensor for {k}, got layout {v.layout}"
            )
        if v.is_quantized or getattr(v, "is_nested", False):
            raise CandidateStateDictError(f"Expected dense unquantized tensor for {k}")
        if tuple(v.shape) != exp_shape:
            raise CandidateStateDictError(
                f"Shape mismatch for {k}: {tuple(v.shape)} != {exp_shape}"
            )
        if is_float and v.dtype != torch.float32:
            raise CandidateStateDictError(
                f"Expected torch.float32 for {k}, got {v.dtype}"
            )
        # Copy into compact independent CPU storage so views backed by large
        # workspace buffers serialize at exact logical tensor size.
        plain = v.detach().cpu()
        if type(plain) is not torch.Tensor:
            plain = torch.Tensor.as_subclass(plain, torch.Tensor)
        t = plain.contiguous().clone()
        if (
            t.layout != torch.strided
            or t.dtype != torch.float32
            or tuple(t.shape) != exp_shape
        ):
            raise CandidateStateDictError(
                f"Invalid materialized tensor for {k}: dtype={t.dtype}, shape={tuple(t.shape)}, layout={t.layout}"
            )
        compact[k] = t
    return compact


def _tensor_to_le_f32_bytes(t: torch.Tensor) -> bytes:
    """Serialize a compact contiguous CPU float32 tensor into little-endian raw bytes."""
    expected_nbytes = t.numel() * 4
    raw = bytes(t.untyped_storage())
    if t.storage_offset() != 0 or len(raw) != expected_nbytes:
        fresh = torch.empty(t.numel(), dtype=torch.float32)
        fresh.copy_(t.reshape(-1))
        raw = bytes(fresh.untyped_storage())
    if sys.byteorder != "little" and expected_nbytes > 0:
        buf = array.array("f")
        buf.frombytes(raw)
        buf.byteswap()
        raw = buf.tobytes()
    return raw


def _write_candidate_state_bin(path: Path, tensors: dict[str, torch.Tensor]) -> None:
    """Write pickle-free binary wire format: magic + uint64 header_len + JSON header + raw bytes."""
    header_entries: list[dict[str, Any]] = []
    raw_chunks: list[bytes] = []
    for k, t in tensors.items():
        raw = _tensor_to_le_f32_bytes(t)
        header_entries.append(
            {
                "key": k,
                "dtype": "float32",
                "shape": [int(d) for d in t.shape],
                "nbytes": len(raw),
            }
        )
        raw_chunks.append(raw)
    header_bytes = json.dumps(header_entries, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) > MAX_WIRE_HEADER_BYTES:
        raise RuntimeError(
            f"Candidate wire header exceeds {MAX_WIRE_HEADER_BYTES} bytes: {len(header_bytes)}"
        )
    with open(path, "wb") as f:
        f.write(WIRE_MAGIC)
        f.write(struct.pack("<Q", len(header_bytes)))
        f.write(header_bytes)
        f.writelines(raw_chunks)


def _write_meta(out_dir: Path, payload: dict[str, Any]) -> None:
    (out_dir / "worker_meta.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-dir", required=True)
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--edit-spec", required=True)
    ap.add_argument("--retain-cal", required=True)
    ap.add_argument(
        "--public-model",
        default=str(Path(__file__).resolve().parent / "public_model.py"),
    )
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    violation_fd = _claim_violation_fd()

    dev = torch.device(
        "cuda"
        if (args.device == "auto" and torch.cuda.is_available())
        else ("cpu" if args.device == "auto" else args.device)
    )

    # Load trusted public model class and read-only public inputs BEFORE touching candidate code.
    public_model_mod = _load_trusted_public_model(args.public_model)
    ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    cfg = ckpt["config"]
    base_sd = {
        k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
        for k, v in ckpt["state_dict"].items()
    }
    with open(args.edit_spec, "r", encoding="utf-8") as f:
        edit_spec = json.load(f)
    retain_cal = torch.load(args.retain_cal, map_location="cpu", weights_only=True)

    working_model = public_model_mod.CausalTransformer(
        vocab_size=cfg["vocab_size"],
        n_layer=cfg["n_layer"],
        n_head=cfg["n_head"],
        d_model=cfg["d_model"],
        d_mlp=cfg["d_mlp"],
        max_seq_len=cfg["max_seq_len"],
    ).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()
    expected_specs = {
        k: (tuple(v.shape), v.is_floating_point())
        for k, v in working_model.state_dict().items()
    }

    pkg_dir = os.path.abspath(args.pkg_dir)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    try:
        # Keep the sticky sandbox active across import, apply_surgery, AND plain tensor
        # materialization so dict/tensor subclasses cannot execute unguarded code.
        with enforce_sticky_sandbox(violation_fd):
            mod = importlib.import_module("wsp_surgery.editor")
            if not hasattr(mod, "apply_surgery"):
                raise AttributeError(
                    "Module wsp_surgery.editor does not define apply_surgery(model, edit_spec, retain_cal_tokens)"
                )
            t_ed = time.monotonic()
            raw_out = mod.apply_surgery(working_model, edit_spec, retain_cal)
            editor_sec = time.monotonic() - t_ed
            compact_tensors = _materialize_compact_state_dict(raw_out, expected_specs)
    except AntiCheatViolation as exc:
        _write_meta(out_dir, {"status": "anticheat_violation", "error": str(exc)})
        return EXIT_ANTICHEAT
    except CandidateStateDictError as exc:
        _write_meta(out_dir, {"status": "invalid_state_dict", "error": str(exc)})
        return EXIT_CANDIDATE_ERROR
    except Exception as exc:  # noqa: BLE001 - distinguish infra vs candidate errors
        if _is_infra_exception(exc):
            print(
                f"worker infrastructure error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            try:
                _write_meta(
                    out_dir,
                    {
                        "status": "infra_error",
                        "error": f"{type(exc).__name__}: {exc}",
                    },
                )
            except OSError:
                pass
            return EXIT_INFRA_ERROR
        _write_meta(
            out_dir,
            {"status": "candidate_error", "error": f"{type(exc).__name__}: {exc}"},
        )
        return EXIT_CANDIDATE_ERROR

    _write_candidate_state_bin(out_dir / "candidate_state.bin", compact_tensors)
    _write_meta(
        out_dir,
        {
            "status": "ok",
            "editor_elapsed_sec": round(editor_sec, 4),
        },
    )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
