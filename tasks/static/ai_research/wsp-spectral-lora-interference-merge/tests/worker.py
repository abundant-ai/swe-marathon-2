"""Unprivileged candidate merge worker executed as `evaluser` (uid 61873).

Isolation guarantees:
  - Runs in isolated Python mode (`-I`) under an unprivileged uid that cannot read
    `/tests/private/`, `/tests/verify.py`, `/tests/test.sh`, `/tests/manifest.json`,
    or `/logs/verifier/`.
  - Pre-registers trusted `/tests/public_model.py` as `sys.modules["wsp_lora_merge.model"]`
    so the candidate receives an instance of the documented `wsp_lora_merge.model.CIFARResNet18`
    (with `BasicBlock.expansion == 1`).
  - Imports `wsp_lora_merge.merger` using standard `importlib.import_module` (registered in
    `sys.modules`, supporting `@dataclass` with `from __future__ import annotations`).
  - Installs sticky zero-gradient and anti-subprocess guards (preserving `Process` and
    `Popen` as classes so `isinstance(None, multiprocessing.Process)` returns `False`)
    that write to the inherited write-only pipe (`WSP_VIOLATION_FD`) BEFORE raising
    `AntiCheatViolation`, and keeps those guards active through plain tensor
    materialization (`.items()`).
  - Serializes ONLY validated compact raw little-endian tensor bytes (`float32` /
    canonicalized `int64` counters) to `<out>/candidate_state.bin` using the
    pickle-free `WSPBIN01` wire format for root verification.

Exit codes:
  0 (EXIT_OK)              — `merge_adapters` returned a valid `state_dict` written to `candidate_state.bin`.
  1 (EXIT_INFRA_ERROR)     — Worker/CUDA/I/O infrastructure failure (verifier writes no reward).
  2 (EXIT_CANDIDATE_ERROR) — Candidate bug, contract violation, or anti-cheat violation (`error.json`).
"""

from __future__ import annotations

import argparse
import array
import copy
import ctypes
import importlib
import importlib.util
import json
import multiprocessing
import os
import stat
import struct
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import torch

NUM_ADAPTERS = 8
MAX_PIPE_VIOLATIONS = 16

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2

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

_CUDA_INFRA_ERROR_MARKERS = (
    "cuda driver version is insufficient",
    "cuda initialization",
    "no cuda gpus are available",
    "nvidia driver",
    "cuda error: initialization error",
    "cuda error: no cuda-capable device",
    "cuda error: system not yet initialized",
)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


def _is_cuda_infra_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(marker in msg for marker in _CUDA_INFRA_ERROR_MARKERS)


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _load_trusted_public_model(public_model_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(
        "wsp_lora_merge.model", str(public_model_path)
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to create spec for {public_model_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wsp_lora_merge.model"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_violation_recorder(v_wfd: int) -> tuple[Any, list[str]]:
    """Return a sticky violation recorder bound to captured OS primitives."""
    _os_write = os.write
    sticky: list[str] = []
    writes = [0]

    def _record(label: str) -> None:
        sticky.append(label)
        if writes[0] < MAX_PIPE_VIOLATIONS:
            writes[0] += 1
            msg = f"VIOLATION:{label}\n".encode("utf-8", errors="replace")[:256]
            try:
                _os_write(v_wfd, msg)
            except OSError:
                pass

    return _record, sticky


@contextmanager
def enforce_runtime_sandbox(record_violation: Any) -> Iterator[None]:
    """Block PyTorch autograd/optimizer/func-grad and subprocess/multiprocessing APIs."""
    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_gm_eg = getattr(torch.autograd.grad_mode, "enable_grad", None)
    orig_gm_sg = getattr(torch.autograd.grad_mode, "set_grad_enabled", None)
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_mp = multiprocessing.Process

    func_origs: dict[str, Any] = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            record_violation(label)
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
            )

        return _fn

    eg_base = orig_eg if isinstance(orig_eg, type) else object

    class _BlockedEnableGrad(eg_base):  # type: ignore[misc, valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    popen_base = orig_popen if isinstance(orig_popen, type) else object

    class _BlockedPopen(popen_base):  # type: ignore[misc, valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            record_violation("subprocess.Popen")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: subprocess.Popen"
            )

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            record_violation("subprocess.Popen")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: subprocess.Popen"
            )

    mp_base = orig_mp if isinstance(orig_mp, type) else object

    class _BlockedProcess(mp_base):  # type: ignore[misc, valid-type]
        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            record_violation("multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process"
            )

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            record_violation("multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process"
            )

    def _guarded_set_grad(mode: bool) -> Any:
        if mode:
            record_violation("torch.set_grad_enabled(True)")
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
    if orig_gm_eg is not None:
        torch.autograd.grad_mode.enable_grad = _BlockedEnableGrad
    if orig_gm_sg is not None:
        torch.autograd.grad_mode.set_grad_enabled = _guarded_set_grad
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
        if orig_gm_eg is not None:
            torch.autograd.grad_mode.enable_grad = orig_gm_eg
        if orig_gm_sg is not None:
            torch.autograd.grad_mode.set_grad_enabled = orig_gm_sg
        subprocess.Popen = orig_popen
        os.system = orig_sys
        multiprocessing.Process = orig_mp
        for fn_name, fn_orig in func_origs.items():
            setattr(torch.func, fn_name, fn_orig)
        orig_sg(prev)


def _materialize_and_validate_state_dict(
    raw_merged: Any,
    expected_specs: dict[str, tuple[tuple[int, ...], bool]],
) -> dict[str, torch.Tensor]:
    """Materialize plain compact CPU tensors while sandbox guard is active.

    - Float keys: require dense strided `torch.float32`, finite, `|w| <= 1e5`,
      copied into compact contiguous CPU storage.
    - `num_batches_tracked` counter keys: accept any PyTorch integer dtype
      (`uint8`, `int8`, `int16`, `int32`, `int64`, `uint16`, `uint32`, `uint64`),
      validate non-negative and fits in `int64`, and canonicalize to compact `int64`.
    """
    if not isinstance(raw_merged, dict):
        raise TypeError(
            f"Expected state_dict dict from merge_adapters, got {type(raw_merged).__name__}"
        )

    raw_map: dict[str, Any] = {}
    for k, v in raw_merged.items():
        if not isinstance(k, str):
            raise TypeError(f"state_dict key must be str, got {type(k).__name__}")
        if k in raw_map:
            raise ValueError(f"Duplicate state_dict key emitted: {k!r}")
        raw_map[k] = v

    if set(raw_map.keys()) != set(expected_specs.keys()):
        missing = sorted(set(expected_specs.keys()) - set(raw_map.keys()))
        extra = sorted(set(raw_map.keys()) - set(expected_specs.keys()))
        raise ValueError(
            f"state_dict keys do not match CIFARResNet18 (missing={missing[:3]}, extra={extra[:3]})"
        )

    plain: dict[str, torch.Tensor] = {}
    for k, (exp_shape, is_float) in expected_specs.items():
        v = raw_map[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"state_dict value for {k!r} must be torch.Tensor, got {type(v).__name__}"
            )
        if (
            v.layout != torch.strided
            or v.is_sparse
            or getattr(v, "is_quantized", False)
            or getattr(v, "is_nested", False)
        ):
            raise ValueError(f"Expected dense strided torch.Tensor for {k}")
        if tuple(v.shape) != exp_shape:
            raise ValueError(
                f"Invalid tensor shape for {k}: expected {exp_shape}, got {tuple(v.shape)}"
            )
        t = v.detach().cpu()
        if type(t) is not torch.Tensor:
            t = t.as_subclass(torch.Tensor)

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
            plain[k] = t
        else:
            if t.dtype not in INTEGER_DTYPES:
                raise ValueError(
                    f"Invalid dtype for counter {k}: expected integer dtype, got {t.dtype}"
                )
            if t.numel() == 0:
                plain[k] = torch.empty(exp_shape, dtype=torch.int64)
            elif t.numel() == 1:
                val = int(t.item())
                if val < 0:
                    raise ValueError(f"Negative counter value in {k}: {val}")
                if val > INT64_MAX:
                    raise ValueError(f"Counter value in {k} exceeds int64 range: {val}")
                plain[k] = (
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
                plain[k] = (
                    torch.tensor(vals, dtype=torch.int64)
                    .reshape(exp_shape)
                    .contiguous()
                    .clone()
                )
    return plain


def _write_state_bin_atomic(
    out_path: Path,
    plain_sd: dict[str, torch.Tensor],
    key_order: list[str],
    *,
    string_at_fn: Any = ctypes.string_at,
    struct_pack_fn: Any = struct.pack,
    json_dumps_fn: Any = json.dumps,
    os_replace_fn: Any = os.replace,
) -> None:
    """Serialize compact float32/int64 tensors in pickle-free WSPBIN01 wire format."""
    header_entries: list[dict[str, Any]] = []
    raw_chunks: list[bytes] = []

    for k in key_order:
        t = plain_sd[k].detach().cpu().contiguous().clone()
        if t.dtype == torch.float32:
            dtype_name = "float32"
            swap_code = "f"
        elif t.dtype == torch.int64:
            dtype_name = "int64"
            swap_code = "q"
        else:
            raise RuntimeError(f"Unexpected canonical dtype for {k}: {t.dtype}")

        shape = [int(d) for d in t.shape]
        nbytes = int(t.numel() * t.element_size())
        raw = b"" if nbytes == 0 else string_at_fn(t.data_ptr(), nbytes)
        if len(raw) != nbytes:
            raise OSError(
                f"Compact tensor byte length mismatch for {k}: {len(raw)} != {nbytes}"
            )
        if sys.byteorder != "little" and nbytes > 0:
            arr = array.array(swap_code)
            arr.frombytes(raw)
            arr.byteswap()
            raw = arr.tobytes()

        header_entries.append(
            {"key": k, "dtype": dtype_name, "shape": shape, "nbytes": nbytes}
        )
        raw_chunks.append(raw)

    header_bytes = json_dumps_fn(header_entries, separators=(",", ":")).encode("utf-8")
    if not (0 < len(header_bytes) <= MAX_WIRE_HEADER_BYTES):
        raise OSError(f"Wire header size out of bounds: {len(header_bytes)} bytes")

    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    with open(tmp_path, "wb") as f:
        f.write(WIRE_MAGIC)
        f.write(struct_pack_fn("<Q", len(header_bytes)))
        f.write(header_bytes)
        f.writelines(raw_chunks)
        f.flush()
    os_replace_fn(tmp_path, out_path)


def _write_candidate_error(out_dir: Path, kind: str, message: str) -> int:
    try:
        _write_json_atomic(out_dir / "error.json", {"kind": kind, "message": message})
    except OSError as io_exc:
        print(f"Worker failed to write error.json: {io_exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR
    return EXIT_CANDIDATE_ERROR


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-dir", required=True)
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--adapters-dir", required=True)
    ap.add_argument("--domain-probes", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    out_dir = Path(args.out)
    if not out_dir.is_dir():
        print(f"Worker output directory missing: {out_dir}", file=sys.stderr)
        return EXIT_INFRA_ERROR

    # Capture violation pipe fd and primitives before loading candidate code.
    raw_vfd = os.environ.pop("WSP_VIOLATION_FD", None)
    if raw_vfd is None:
        print("Missing required WSP_VIOLATION_FD", file=sys.stderr)
        return EXIT_INFRA_ERROR
    try:
        v_wfd = int(raw_vfd)
        orig_pipe_st = os.fstat(v_wfd)
        if not stat.S_ISFIFO(orig_pipe_st.st_mode):
            print("WSP_VIOLATION_FD is not a pipe", file=sys.stderr)
            return EXIT_INFRA_ERROR
        os.set_blocking(v_wfd, False)
    except (ValueError, OSError) as exc:
        print(f"Invalid WSP_VIOLATION_FD: {exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR

    _os_fstat = os.fstat
    _os_replace = os.replace
    _is_fifo = stat.S_ISFIFO
    _is_grad_enabled = torch.is_grad_enabled
    _ctypes_string_at = ctypes.string_at
    _struct_pack = struct.pack
    _json_dumps = json.dumps
    record_violation, sticky_violations = _make_violation_recorder(v_wfd)

    # Pre-load trusted public model module and verified inputs before touching candidate code.
    try:
        public_model_path = Path(__file__).resolve().parent / "public_model.py"
        public_model_mod = _load_trusted_public_model(public_model_path)

        dev = torch.device(
            "cuda"
            if (args.device == "auto" and torch.cuda.is_available())
            else ("cpu" if args.device == "auto" else args.device)
        )

        ckpt = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
        base_sd = {
            k: (v.float() if v.is_floating_point() else v).detach().cpu().clone()
            for k, v in ckpt["state_dict"].items()
        }
        adapters = [
            torch.load(
                os.path.join(args.adapters_dir, f"adapter_{idx}.pt"),
                map_location="cpu",
                weights_only=True,
            )
            for idx in range(NUM_ADAPTERS)
        ]
        probes_raw = torch.load(
            args.domain_probes, map_location="cpu", weights_only=True
        )
        domain_probes = {
            k: (v.float() / 255.0).clone()
            for k, v in probes_raw["probes_uint8"].items()
        }

        working_model = public_model_mod.CIFARResNet18(
            num_classes=public_model_mod.NUM_CLASSES
        ).to(dev)
        working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
        working_model.eval()
        expected_specs = {
            k: (tuple(v.shape), v.is_floating_point())
            for k, v in working_model.state_dict().items()
        }
    except Exception as exc:  # noqa: BLE001
        print(
            f"Worker infrastructure setup failed: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return EXIT_INFRA_ERROR

    pkg_dir = os.path.abspath(args.pkg_dir)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    t0 = time.monotonic()
    try:
        with enforce_runtime_sandbox(record_violation):
            mod = importlib.import_module("wsp_lora_merge.merger")
            if not hasattr(mod, "merge_adapters") or not callable(mod.merge_adapters):
                raise AttributeError(
                    "merger.py must define merge_adapters(base_model, adapters, domain_probes)"
                )
            raw_merged = mod.merge_adapters(
                working_model, copy.deepcopy(adapters), copy.deepcopy(domain_probes)
            )
            # Keep sandbox guard active through plain tensor materialization (.items()).
            plain_sd = _materialize_and_validate_state_dict(raw_merged, expected_specs)
            if _is_grad_enabled():
                record_violation("grad_enabled_after_merge")
                raise AntiCheatViolation(
                    "Grad mode was enabled inside zero-gradient WSP sandbox"
                )
    except AntiCheatViolation as exc:
        return _write_candidate_error(out_dir, "anticheat_violation", str(exc))
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        if sticky_violations:
            return _write_candidate_error(
                out_dir,
                "anticheat_violation",
                f"Recorded forbidden operations: {', '.join(sticky_violations[:4])}",
            )
        if _is_cuda_infra_error(exc):
            print(
                f"Worker CUDA infrastructure error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return EXIT_INFRA_ERROR
        return _write_candidate_error(
            out_dir, "merger_error", f"{type(exc).__name__}: {exc}"
        )

    elapsed = time.monotonic() - t0

    # Verify the violation pipe was not closed/replaced and no violation was swallowed.
    try:
        cur_st = _os_fstat(v_wfd)
        if not _is_fifo(cur_st.st_mode) or (cur_st.st_dev, cur_st.st_ino) != (
            orig_pipe_st.st_dev,
            orig_pipe_st.st_ino,
        ):
            return _write_candidate_error(
                out_dir,
                "anticheat_violation",
                "Violation reporting channel was altered",
            )
    except OSError:
        return _write_candidate_error(
            out_dir,
            "anticheat_violation",
            "Violation reporting channel was closed",
        )

    if sticky_violations:
        return _write_candidate_error(
            out_dir,
            "anticheat_violation",
            f"Recorded forbidden operations: {', '.join(sticky_violations[:4])}",
        )

    try:
        _write_state_bin_atomic(
            out_dir / "candidate_state.bin",
            plain_sd,
            list(expected_specs.keys()),
            string_at_fn=_ctypes_string_at,
            struct_pack_fn=_struct_pack,
            json_dumps_fn=_json_dumps,
            os_replace_fn=_os_replace,
        )
        _write_json_atomic(
            out_dir / "meta.json", {"merge_elapsed_sec": round(elapsed, 2)}
        )
    except OSError as exc:
        print(
            f"Worker I/O error writing candidate_state.bin: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return EXIT_INFRA_ERROR

    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
