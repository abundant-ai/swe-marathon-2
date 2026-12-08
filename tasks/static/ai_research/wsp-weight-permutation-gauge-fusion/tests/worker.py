"""Unprivileged candidate execution worker for wsp-weight-permutation-gauge-fusion.

Runs as `evaluser` (uid 61873) with access ONLY to:
  - the staged read-only candidate package (`--pkg-root`),
  - approved read-only public inputs (`--public-data-dir`, e.g. `/app/data`),
  - its private output directory (`--out`),
  - an inherited write-only violation pipe fd (`WSP_VIOLATION_FD`).

Exit codes:
  0 (EXIT_OK): Candidate returned a valid tensor dict written to `<out>/candidate_state.bin`
     in the pickle-free `WSPBIN01` raw binary tensor wire format.
  2 (EXIT_CANDIDATE_ERROR): Candidate error (anti-cheat violation, import error, runtime
     error, or invalid return contract), described in `<out>/worker_error.json`.
  1 (EXIT_INFRA_ERROR): Worker infrastructure error (broken environment, missing trusted
     inputs, CUDA device/driver failure, or host I/O error).
"""

from __future__ import annotations

import argparse
import array
import copy
import errno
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
from torch import nn

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2

WIRE_MAGIC = b"WSPBIN01"
MAX_WIRE_HEADER_BYTES = 1 << 20

CLASS_SUBSETS: list[list[int]] = [
    list(range(40)),
    list(range(20, 60)),
    list(range(40, 80)),
    list(range(60, 100)),
]
MAX_VIOLATION_PIPE_BYTES = 4096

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

_CUDA_INFRA_MARKERS = (
    "cuda error: driver shutting down",
    "cuda error: device is lost",
    "cuda error: ecc uncorrectable",
    "cuda error: hardware stack error",
    "cuda error: initialization error",
    "cuda error: invalid device context",
    "cuda error: no kernel image",
    "cuda error: system not ready",
    "cuda error: the launch timed out",
    "cuda error: unknown error",
    "cuda error: all cuda-capable devices are busy",
    "cuda driver version is insufficient",
    "cuda initialization:",
    "no cuda-capable device",
    "cublas_status_not_initialized",
    "cudnn_status_internal_error",
)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


def _is_runtime_infra_error(exc: BaseException) -> bool:
    """Return True for recognized CUDA hardware/driver or host I/O failures (not candidate bugs)."""
    if isinstance(exc, OSError) and exc.errno == errno.EIO:
        return True
    oom_cls = getattr(torch.cuda, "OutOfMemoryError", ())
    if isinstance(exc, RuntimeError) and not (oom_cls and isinstance(exc, oom_cls)):
        msg = str(exc).lower()
        return any(marker in msg for marker in _CUDA_INFRA_MARKERS)
    return False


def _load_trusted_public_model(public_model_path: str) -> Any:
    spec = importlib.util.spec_from_file_location("wsp_fusion.model", public_model_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load trusted public_model from {public_model_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wsp_fusion.model"] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop("wsp_fusion.model", None)
        raise
    return mod


@contextmanager
def enforce_sticky_sandbox(violation_fd: int) -> Iterator[list[str]]:
    """Block autograd/optimizer/func-grad and process spawning, recording violations to an inherited pipe."""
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

    recorded: list[str] = []
    bytes_written = 0

    def _record_violation(label: str) -> None:
        nonlocal bytes_written
        recorded.append(label)
        payload = f"{label}\n".encode("utf-8", errors="replace")
        if bytes_written < MAX_VIOLATION_PIPE_BYTES:
            chunk = payload[: MAX_VIOLATION_PIPE_BYTES - bytes_written]
            try:
                written = os.write(violation_fd, chunk)
                bytes_written += max(0, written)
            except OSError:
                pass

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            _record_violation(label)
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
            )

        return _fn

    eg_base: type[Any] = orig_eg if isinstance(orig_eg, type) else object

    class _BlockedEnableGrad(eg_base):  # type: ignore[misc, valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            _record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    mp_base: type[Any] = orig_mp if isinstance(orig_mp, type) else object

    class _BlockedProcess(mp_base):  # type: ignore[misc, valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            _record_violation("multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process"
            )

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _record_violation("multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process"
            )

    def _guarded_set_grad(mode: bool) -> Any:
        if mode:
            _record_violation("torch.set_grad_enabled(True)")
            raise AntiCheatViolation(
                "Forbidden operation: torch.set_grad_enabled(True)"
            )
        return orig_sg(False)

    torch.Tensor.backward = _forbid("torch.Tensor.backward")
    torch.autograd.backward = _forbid("torch.autograd.backward")
    torch.autograd.grad = _forbid("torch.autograd.grad")
    torch.optim.Optimizer.__init__ = _forbid("torch.optim.Optimizer.__init__")
    torch.enable_grad = _BlockedEnableGrad
    torch.set_grad_enabled = _guarded_set_grad
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    multiprocessing.Process = _BlockedProcess
    for fn_name in func_origs:
        setattr(torch.func, fn_name, _forbid(f"torch.func.{fn_name}"))

    prev = torch.is_grad_enabled()
    orig_sg(False)
    try:
        yield recorded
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


def _write_error(out_dir: Path, kind: str, message: str) -> None:
    tmp_path = out_dir / "worker_error.json.tmp"
    tmp_path.write_text(
        json.dumps({"kind": kind, "message": message}, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, out_dir / "worker_error.json")


def _canonicalize_integer_tensor(
    key: str, t: torch.Tensor, exp_shape: tuple[int, ...]
) -> torch.Tensor:
    """Validate non-negative integer tensor fitting in int64 and canonicalize to compact int64."""
    if t.dtype not in INTEGER_DTYPES:
        raise ValueError(
            f"Expected integer dtype for bookkeeping buffer {key}, got {t.dtype}"
        )
    if t.numel() == 0:
        return torch.empty(exp_shape, dtype=torch.int64)
    if UINT64_DTYPE is not None and t.dtype == UINT64_DTYPE:
        vals = t.reshape(-1).tolist()
        for val in vals:
            if val < 0 or val > INT64_MAX:
                raise ValueError(
                    f"Integer buffer {key} value {val} out of non-negative int64 range"
                )
        return (
            torch.tensor(vals, dtype=torch.int64)
            .reshape(exp_shape)
            .contiguous()
            .clone()
        )
    if t.dtype in UNSIGNED_SMALL_INT_DTYPES:
        # uint8/uint16/uint32 are strictly non-negative and always <= INT64_MAX;
        # cast directly to int64 without invoking unsupported uint16 comparison kernels.
        return t.to(dtype=torch.int64).contiguous().clone()
    t64 = t.to(dtype=torch.int64).contiguous().clone()
    if not bool((t64 >= 0).all().item()):
        raise ValueError(f"Negative integer buffer value in {key}")
    return t64


def _extract_and_canonicalize_state_dict(
    candidate: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Materialize plain compact CPU tensors while sandbox is still active.

    Float entries must be dense strided exact torch.float32.
    Integer bookkeeping entries (num_batches_tracked) may be any dense strided PyTorch
    integer dtype with non-negative values fitting in int64, canonicalized to int64.
    """
    if not isinstance(candidate, dict):
        raise TypeError(
            f"align_and_fuse must return a state_dict dict, got {type(candidate).__name__}"
        )
    raw_map: dict[str, Any] = {}
    for k, v in candidate.items():
        if not isinstance(k, str):
            raise TypeError(f"state_dict key must be str, got {type(k).__name__}")
        if k in raw_map:
            raise ValueError(f"Duplicate state_dict key: {k}")
        raw_map[k] = v

    if set(raw_map.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(raw_map.keys()))
        extra = sorted(set(raw_map.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict keys mismatch: missing={missing[:5]}, extra={extra[:5]}"
        )

    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = raw_map[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"state_dict value for {k!r} must be torch.Tensor, got {type(v).__name__}"
            )
        layout = torch.Tensor.layout.__get__(v)
        if layout != torch.strided:
            raise ValueError(
                f"Expected dense strided tensor for {k}, got layout {layout}"
            )
        plain = torch.Tensor.as_subclass(v, torch.Tensor)
        if tuple(plain.shape) != exp_shape:
            raise ValueError(
                f"Invalid shape for {k}: got {tuple(plain.shape)}, expected {exp_shape}"
            )
        # Compact independent contiguous CPU copy drops any oversized view backing storage.
        t = plain.detach().contiguous().clone().cpu()
        if is_float:
            if t.dtype != torch.float32:
                raise ValueError(f"Expected exact torch.float32 for {k}, got {t.dtype}")
            clean[k] = t
        else:
            clean[k] = _canonicalize_integer_tensor(k, t, exp_shape)
    return clean


def _tensor_to_le_bytes(t: torch.Tensor) -> bytes:
    """Serialize a compact contiguous CPU float32/int64 tensor to little-endian raw bytes."""
    t_c = t.detach().cpu().contiguous().clone()
    expected_nbytes = t_c.numel() * t_c.element_size()
    raw = bytes(t_c.untyped_storage())
    if len(raw) != expected_nbytes:
        raise RuntimeError(
            f"Unexpected compact storage length: got {len(raw)}, expected {expected_nbytes}"
        )
    if sys.byteorder != "little" and expected_nbytes > 0:
        typecode = "f" if t_c.dtype == torch.float32 else "q"
        arr = array.array(typecode)
        arr.frombytes(raw)
        arr.byteswap()
        raw = arr.tobytes()
    return raw


def _write_wire_state_dict(state_dict: dict[str, torch.Tensor], out_path: Path) -> None:
    """Write pickle-free WSPBIN01 binary tensor wire format atomically."""
    header: list[dict[str, Any]] = []
    payload_chunks: list[bytes] = []
    for k, t in state_dict.items():
        if t.dtype == torch.float32:
            dtype_name = "float32"
        elif t.dtype == torch.int64:
            dtype_name = "int64"
        else:
            raise RuntimeError(f"Unsupported wire dtype for {k}: {t.dtype}")
        raw = _tensor_to_le_bytes(t)
        header.append(
            {
                "key": k,
                "dtype": dtype_name,
                "shape": list(t.shape),
                "nbytes": len(raw),
            }
        )
        payload_chunks.append(raw)

    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) == 0 or len(header_bytes) > MAX_WIRE_HEADER_BYTES:
        raise RuntimeError(
            f"Invalid wire header length: {len(header_bytes)} (limit {MAX_WIRE_HEADER_BYTES})"
        )
    tmp_path = out_path.with_suffix(".bin.tmp")
    with open(tmp_path, "wb") as f:
        f.write(WIRE_MAGIC)
        f.write(struct.pack("<Q", len(header_bytes)))
        f.write(header_bytes)
        f.writelines(payload_chunks)
        f.flush()
    os.replace(tmp_path, out_path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-root", required=True)
    ap.add_argument("--public-data-dir", required=True)
    ap.add_argument("--public-model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    out_dir = Path(args.out)
    fd_str = os.environ.pop("WSP_VIOLATION_FD", None)
    if fd_str is None:
        print("Missing WSP_VIOLATION_FD", file=sys.stderr)
        return EXIT_INFRA_ERROR
    try:
        violation_fd = int(fd_str)
    except ValueError:
        print(f"Invalid WSP_VIOLATION_FD: {fd_str!r}", file=sys.stderr)
        return EXIT_INFRA_ERROR

    try:
        dev = torch.device(
            "cuda"
            if (args.device == "auto" and torch.cuda.is_available())
            else ("cpu" if args.device == "auto" else args.device)
        )
        pub_mod = _load_trusted_public_model(args.public_model)

        ref_model = pub_mod.CIFARResNet18(num_classes=pub_mod.NUM_CLASSES)
        expected_specs: dict[str, tuple[tuple[int, ...], bool]] = {
            k: (tuple(v.shape), v.is_floating_point())
            for k, v in ref_model.state_dict().items()
        }
        del ref_model

        models_dir = Path(args.public_data_dir) / "models"
        cal_path = Path(args.public_data_dir) / "cal_unlabeled.pt"

        models: list[nn.Module] = []
        subsets: list[list[int]] = []
        for idx in range(4):
            payload = torch.load(
                models_dir / f"model_{idx}.pt",
                map_location="cpu",
                weights_only=True,
            )
            sd = {
                k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
                for k, v in payload["state_dict"].items()
            }
            m = pub_mod.CIFARResNet18(num_classes=pub_mod.NUM_CLASSES).to(dev)
            m.load_state_dict(sd, strict=True)
            m.eval()
            models.append(m)
            subsets.append(list(payload.get("class_subset", CLASS_SUBSETS[idx])))

        cal_raw = torch.load(cal_path, map_location="cpu", weights_only=True)
        cal_imgs = cal_raw["images_uint8"].float() / 255.0

        pkg_root = str(Path(args.pkg_root).resolve())
        if pkg_root not in sys.path:
            sys.path.insert(0, pkg_root)
    except Exception as exc:  # noqa: BLE001
        print(f"Worker setup failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            os.close(violation_fd)
        except OSError:
            pass
        return EXIT_INFRA_ERROR

    t0 = time.monotonic()
    exit_code = EXIT_OK
    clean_tensors: dict[str, torch.Tensor] | None = None
    elapsed = 0.0
    try:
        with enforce_sticky_sandbox(violation_fd):
            mod = importlib.import_module("wsp_fusion.fuser")
            if not hasattr(mod, "align_and_fuse"):
                raise AttributeError(
                    "fuser.py must define align_and_fuse(models, model_class_subsets, unlabeled_images)"
                )
            raw_out = mod.align_and_fuse(
                models, copy.deepcopy(subsets), cal_imgs.clone()
            )
            elapsed = round(time.monotonic() - t0, 2)
            # Keep guard active through plain tensor materialization (.items()).
            clean_tensors = _extract_and_canonicalize_state_dict(
                raw_out, expected_specs
            )
    except AntiCheatViolation as exc:
        try:
            _write_error(out_dir, "anticheat", str(exc))
            exit_code = EXIT_CANDIDATE_ERROR
        except OSError as io_exc:
            print(
                f"Worker failed to write anticheat error: {io_exc}",
                file=sys.stderr,
            )
            exit_code = EXIT_INFRA_ERROR
    except BaseException as exc:  # noqa: BLE001 - catch candidate errors including SystemExit
        if _is_runtime_infra_error(exc):
            print(
                f"Worker runtime infrastructure error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            exit_code = EXIT_INFRA_ERROR
        else:
            try:
                _write_error(out_dir, "fuser_error", f"{type(exc).__name__}: {exc}")
                exit_code = EXIT_CANDIDATE_ERROR
            except OSError as io_exc:
                print(
                    f"Worker failed to write candidate error: {io_exc}",
                    file=sys.stderr,
                )
                exit_code = EXIT_INFRA_ERROR
    finally:
        try:
            os.close(violation_fd)
        except OSError:
            pass

    if exit_code == EXIT_OK and clean_tensors is not None:
        try:
            _write_wire_state_dict(clean_tensors, out_dir / "candidate_state.bin")
        except Exception as exc:  # noqa: BLE001
            print(
                f"Worker failed to publish candidate_state.bin: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return EXIT_INFRA_ERROR
        try:
            meta_tmp = out_dir / "worker_meta.json.tmp"
            meta_tmp.write_text(
                json.dumps({"elapsed_sec": elapsed}, indent=2),
                encoding="utf-8",
            )
            os.replace(meta_tmp, out_dir / "worker_meta.json")
        except OSError:
            pass

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
