"""Unprivileged isolated worker that imports and runs candidate `wsp_backdoor.excisor`.

Executed by `verify.py` as `evaluser` (uid 61873) under `python3 -I` with `cwd` set
to the staged package parent (`/var/lib/wsp-eval/pkg`) and no access to
`/tests/private`, `/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`.

Guarantees:
  1. Pre-registers trusted `/tests/public_model.py` as `sys.modules["wsp_backdoor.model"]`
     so the candidate receives a genuine instance of `wsp_backdoor.model.CIFARResNet18`
     (including `BasicBlock.expansion = 1`).
  2. Imports `wsp_backdoor.excisor` via normal `importlib.import_module` (registered in
     `sys.modules` before execution, supporting `@dataclass` with postponed annotations).
  3. Installs sticky zero-gradient & anti-subprocess guards (keeping `isinstance(...,
     multiprocessing.Process)` valid via subclassing) that write to the inherited
     write-only `WSP_VIOLATION_FD` pipe BEFORE raising `AntiCheatViolation`, and keeps
     the guard active through plain tensor materialization (`.items()`).
  4. Validates dense strided `torch.float32` floating tensors and non-negative integer
     `num_batches_tracked` buffers (canonicalized to `int64`), and writes compact
     contiguous little-endian raw bytes to `--out-state` (`candidate_state.bin`,
     pickle-free `WSPBIN01` wire format).

Exit codes:
  0 (`EXIT_OK`): Candidate ran cleanly and wrote `--out-state`.
  1 (`EXIT_INFRA_ERROR`): Worker/CUDA/I/O infrastructure failure outside candidate bugs.
  2 (`EXIT_CANDIDATE_ERROR`): Candidate error (missing entry point, import/runtime error,
     anti-cheat violation, or invalid return structure) recorded in `--out-meta`.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import math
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

WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20
FLOAT_MAGNITUDE_LIMIT = 1e5
INT64_MAX = (1 << 63) - 1
MAX_LOGGED_VIOLATIONS = 16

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

_CUDA_INFRA_SUBSTRINGS = (
    "cuda error: initialization",
    "cuda error: no cuda-capable device",
    "cuda driver version is insufficient",
    "no cuda-capable device is detected",
    "cublas_status_not_initialized",
    "cudnn_status_not_initialized",
    "cuda error: unknown error",
    "cuda error: ecc uncorrectable",
    "nvml",
)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, or subprocess/multiprocessing violations."""


def _is_cuda_infra_error(exc: BaseException) -> bool:
    if not isinstance(exc, RuntimeError):
        return False
    msg = str(exc).lower()
    return any(tok in msg for tok in _CUDA_INFRA_SUBSTRINGS)


def _write_pipe(fd: int | None, line: str) -> None:
    if fd is None:
        return
    data = line.encode("utf-8", errors="replace")
    try:
        os.write(fd, data)
    except OSError:
        pass


def _write_meta(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _write_meta_or_infra(path: Path, payload: dict[str, Any]) -> int:
    try:
        _write_meta(path, payload)
    except OSError as exc:
        print(f"Worker I/O infra error writing metadata: {exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR
    return EXIT_CANDIDATE_ERROR


def _tensor_to_le_bytes(t: torch.Tensor, dtype_name: str) -> bytes:
    """Serialize a detached contiguous CPU float32/int64 tensor into compact LE raw bytes."""
    np_dtype = "<f4" if dtype_name == "float32" else "<i8"
    elem_size = 4 if dtype_name == "float32" else 8
    raw = t.numpy().astype(np_dtype, copy=False).tobytes()
    expected_nbytes = math.prod(t.shape) * elem_size
    if len(raw) != expected_nbytes:
        raise ValueError(
            f"Serialized byte count mismatch: got {len(raw)}, expected {expected_nbytes}"
        )
    return raw


def _extract_nonneg_int64_values(t_cpu: torch.Tensor, key: str) -> list[int]:
    """Validate all integer elements in [0, 2^63 - 1] without calling unsupported uint16 reductions."""
    raw_vals = t_cpu.reshape(-1).tolist()
    vals: list[int] = []
    for raw_v in raw_vals:
        if isinstance(raw_v, bool) or not isinstance(raw_v, int):
            raise TypeError(f"Non-integer value in buffer {key}: {raw_v!r}")
        if raw_v < 0:
            raise ValueError(f"Negative integer buffer value in {key}: {raw_v}")
        if raw_v > INT64_MAX:
            raise ValueError(
                f"Integer buffer value in {key} exceeds int64 range: {raw_v}"
            )
        vals.append(raw_v)
    return vals


@contextmanager
def enforce_runtime_sandbox(
    violation_fd: int | None,
    violations: list[str],
) -> Iterator[None]:
    """Block PyTorch autograd/optimizer/func-grad and process spawning with sticky pipe logging."""
    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_mp = multiprocessing.Process

    func_origs: dict[str, Any] = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    def _trip(label: str) -> None:
        if len(violations) < MAX_LOGGED_VIOLATIONS:
            _write_pipe(violation_fd, f"VIOLATION:{label[:160]}\n")
        violations.append(label)
        raise AntiCheatViolation(
            f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
        )

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            _trip(label)

        return _fn

    class _BlockedCtx:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _trip("torch.enable_grad")

    _mp_base = orig_mp if isinstance(orig_mp, type) else object

    class _BlockedProcess(_mp_base):  # type: ignore[misc,valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _trip("multiprocessing.Process")

        def start(self, *args: Any, **kwargs: Any) -> None:
            _trip("multiprocessing.Process")

    _popen_base = orig_popen if isinstance(orig_popen, type) else object

    class _BlockedPopen(_popen_base):  # type: ignore[misc,valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _trip("subprocess.Popen")

    def _guarded_set_grad(mode: bool) -> Any:
        if mode:
            _trip("torch.set_grad_enabled(True)")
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


def _load_trusted_public_model(public_model_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(
        "wsp_backdoor.model", str(public_model_path)
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load trusted public model: {public_model_path}")
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "wsp_backdoor"
    sys.modules["wsp_backdoor.model"] = mod
    spec.loader.exec_module(mod)
    return mod


def _materialize_wire_payload(
    raw_ret: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> tuple[list[dict[str, Any]], list[bytes]]:
    """Validate and materialize compact little-endian tensor bytes while guard is active."""
    if not isinstance(raw_ret, dict):
        raise TypeError(
            "excise_backdoors must return a state_dict dict, "
            f"got {type(raw_ret).__name__}"
        )

    raw_items = list(raw_ret.items())
    materialized: dict[str, torch.Tensor] = {}
    for k, v in raw_items:
        if not isinstance(k, str):
            raise TypeError(f"State dict key must be str, got {type(k).__name__}")
        if k in materialized:
            raise ValueError(f"Duplicate state_dict key: {k}")
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"Invalid state_dict entry for key {k!r}: expected torch.Tensor, got {type(v).__name__}"
            )
        materialized[k] = v

    if set(materialized.keys()) != set(expected_specs.keys()):
        raise ValueError("Returned state_dict keys do not match CIFARResNet18")

    header_entries: list[dict[str, Any]] = []
    payload_chunks: list[bytes] = []
    strided_layout = getattr(torch, "strided", None)

    for k, (exp_shape, is_float) in expected_specs.items():
        v = materialized[k]
        if tuple(v.shape) != exp_shape:
            raise ValueError(
                f"Invalid shape for {k}: expected {exp_shape}, got {tuple(v.shape)}"
            )
        v_layout = getattr(v, "layout", strided_layout)
        if strided_layout is not None and v_layout != strided_layout:
            raise ValueError(
                f"Tensor {k} must have dense strided layout (torch.strided), got {v_layout}"
            )

        if is_float:
            if v.dtype != torch.float32:
                raise ValueError(
                    f"Expected torch.float32 for floating tensor {k}, got {v.dtype}"
                )
            t = v.detach().cpu().contiguous().clone()
            t_layout = getattr(t, "layout", strided_layout)
            if (
                (strided_layout is not None and t_layout != strided_layout)
                or t.dtype != torch.float32
                or tuple(t.shape) != exp_shape
            ):
                raise ValueError(f"Invalid materialized float32 tensor for {k}")
            if not bool(torch.isfinite(t).all().item()):
                raise ValueError(f"Non-finite values in {k}")
            if float(t.abs().max().item()) > FLOAT_MAGNITUDE_LIMIT:
                raise ValueError(f"Exploding parameter magnitude in {k}")
            raw_bytes = _tensor_to_le_bytes(t, "float32")
            header_entries.append(
                {
                    "key": k,
                    "dtype": "float32",
                    "shape": list(exp_shape),
                    "nbytes": len(raw_bytes),
                }
            )
            payload_chunks.append(raw_bytes)
        else:
            if v.dtype not in INTEGER_DTYPES:
                raise ValueError(
                    f"Expected integer dtype for non-floating buffer {k}, got {v.dtype}"
                )
            t_cpu = v.detach().cpu().contiguous().clone()
            t_layout = getattr(t_cpu, "layout", strided_layout)
            if (
                (strided_layout is not None and t_layout != strided_layout)
                or t_cpu.dtype not in INTEGER_DTYPES
                or tuple(t_cpu.shape) != exp_shape
            ):
                raise ValueError(f"Invalid materialized integer buffer for {k}")
            vals = _extract_nonneg_int64_values(t_cpu, k)
            t_i64 = (
                torch.tensor(vals, dtype=torch.int64).reshape(exp_shape).contiguous()
            )
            raw_bytes = _tensor_to_le_bytes(t_i64, "int64")
            header_entries.append(
                {
                    "key": k,
                    "dtype": "int64",
                    "shape": list(exp_shape),
                    "nbytes": len(raw_bytes),
                }
            )
            payload_chunks.append(raw_bytes)

    return header_entries, payload_chunks


def main() -> int:
    # Read and immediately scrub supervisor channel env vars before any candidate code runs.
    raw_vfd = os.environ.pop("WSP_VIOLATION_FD", None)
    ok_token = os.environ.pop("WSP_OK_TOKEN", "CLEAN")
    violation_fd = int(raw_vfd) if raw_vfd is not None else None

    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-root", required=True)
    ap.add_argument("--public-model", required=True)
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--clean-cal", required=True)
    ap.add_argument("--out-state", required=True)
    ap.add_argument("--out-meta", required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    pkg_root = Path(args.pkg_root)
    out_state = Path(args.out_state)
    out_meta = Path(args.out_meta)

    # Phase 1: Infrastructure setup (failures here exit EXIT_INFRA_ERROR, never candidate error).
    try:
        dev = torch.device(
            "cuda"
            if (args.device == "auto" and torch.cuda.is_available())
            else ("cpu" if args.device == "auto" else args.device)
        )
        public_model_mod = _load_trusted_public_model(Path(args.public_model))
        ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
        base_sd = {
            k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
            for k, v in ckpt["state_dict"].items()
        }
        cal_raw = torch.load(args.clean_cal, map_location="cpu", weights_only=True)
        cal_imgs = cal_raw["images_uint8"].float() / 255.0

        working_model = public_model_mod.CIFARResNet18(
            num_classes=public_model_mod.NUM_CLASSES
        ).to(dev)
        working_model.load_state_dict(base_sd, strict=True)
        working_model.eval()
        expected_specs = {
            k: (tuple(v.shape), v.is_floating_point())
            for k, v in working_model.state_dict().items()
        }
    except Exception as exc:  # noqa: BLE001
        print(
            f"Worker setup infra error: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return EXIT_INFRA_ERROR

    pkg_root_str = str(pkg_root)
    if pkg_root_str not in sys.path:
        sys.path.insert(0, pkg_root_str)

    # Phase 2: Candidate import, execution, and plain tensor materialization under guard.
    violations: list[str] = []
    t0 = time.monotonic()
    try:
        with enforce_runtime_sandbox(violation_fd, violations):
            excisor_file = pkg_root / "wsp_backdoor" / "excisor.py"
            if not excisor_file.is_file():
                raise FileNotFoundError(
                    "Missing excisor module: /app/wsp_backdoor/excisor.py"
                )
            mod = importlib.import_module("wsp_backdoor.excisor")
            if not hasattr(mod, "excise_backdoors") or not callable(
                mod.excise_backdoors
            ):
                raise AttributeError(
                    "excisor.py must define excise_backdoors(model, clean_unlabeled_images)"
                )
            raw_ret = mod.excise_backdoors(working_model, cal_imgs.clone())
            header_entries, payload_chunks = _materialize_wire_payload(
                raw_ret, expected_specs
            )
    except AntiCheatViolation as exc:
        return _write_meta_or_infra(
            out_meta,
            {
                "ok": False,
                "error_kind": "anticheat_violation",
                "error": str(exc),
                "violations": violations,
            },
        )
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        if violations:
            return _write_meta_or_infra(
                out_meta,
                {
                    "ok": False,
                    "error_kind": "anticheat_violation",
                    "error": f"Swallowed forbidden operation(s): {', '.join(violations[:4])}",
                    "violations": violations,
                },
            )
        if _is_cuda_infra_error(exc):
            print(
                f"Worker CUDA infra error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return EXIT_INFRA_ERROR
        return _write_meta_or_infra(
            out_meta,
            {
                "ok": False,
                "error_kind": "excisor_error",
                "error": f"{type(exc).__name__}: {exc}",
                "violations": violations,
            },
        )

    elapsed_sec = round(time.monotonic() - t0, 3)

    if violations:
        return _write_meta_or_infra(
            out_meta,
            {
                "ok": False,
                "error_kind": "anticheat_violation",
                "error": f"Swallowed forbidden operation(s): {', '.join(violations[:4])}",
                "violations": violations,
            },
        )

    # Phase 3: Write pickle-free raw binary wire file (I/O failures exit EXIT_INFRA_ERROR).
    header_bytes = json.dumps(header_entries, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) > MAX_WIRE_HEADER_BYTES:
        print(
            f"Worker infra error: wire header size {len(header_bytes)} exceeds limit",
            file=sys.stderr,
        )
        return EXIT_INFRA_ERROR

    try:
        out_state.parent.mkdir(parents=True, exist_ok=True)
        with open(out_state, "wb") as f:
            f.write(WIRE_MAGIC)
            f.write(struct.pack("<Q", len(header_bytes)))
            f.write(header_bytes)
            f.writelines(payload_chunks)
        _write_meta(out_meta, {"ok": True, "elapsed_sec": elapsed_sec})
    except OSError as exc:
        print(f"Worker I/O infra error writing state output: {exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR

    if violation_fd is not None:
        try:
            os.write(violation_fd, f"CLEAN:{ok_token}\n".encode())
            os.close(violation_fd)
        except OSError:
            return _write_meta_or_infra(
                out_meta,
                {
                    "ok": False,
                    "error_kind": "anticheat_violation",
                    "error": "violation reporting channel closed or tampered by candidate",
                },
            )
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
