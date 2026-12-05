"""Unprivileged persistent worker process for candidate ContinualWeightEditor execution.

Runs as `evaluser` (uid 61873) with isolated Python (`-I`), no access to `/tests/private`,
`/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`. Communicates with the root
supervisor exclusively over dedicated command/response pipes plus pickle-free `WSPBIN01`
raw binary tensor bundles (read-only `/var/lib/wsp-eval/req/req.bin`, evaluser-owned
`/var/lib/wsp-eval/out/resp_*.bin`) and a tamper-proof write-only violation pipe.
"""

from __future__ import annotations

import argparse
import array
import collections
import functools
import importlib
import importlib.util
import json
import math
import multiprocessing
import os
import stat
import struct
import subprocess
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn

_np_ascontiguousarray = np.ascontiguousarray
_np_frombuffer = np.frombuffer

NUM_BASE_CLASSES = 40
NUM_TOTAL_CLASSES = 81
MAX_FLOAT_ABS = 1e5
INT64_MAX = (1 << 63) - 1

WIRE_MAGIC = b"WSPBIN01"
WIRE_MAX_HEADER_BYTES = 1024 * 1024  # 1 MiB
WIRE_MAX_TOTAL_BYTES = 128 * 1024 * 1024  # 128 MiB
WIRE_MAX_NDIMS = 8

_WIRE_DTYPES: dict[str, tuple[torch.dtype, str, int]] = {
    "float32": (torch.float32, "<f4", 4),
    "int64": (torch.int64, "<i8", 8),
}

ALLOWED_INT_DTYPES: tuple[torch.dtype, ...] = tuple(
    dt
    for dt in (
        torch.uint8,
        torch.int8,
        torch.int16,
        torch.int32,
        torch.int64,
        getattr(torch, "uint16", None),
        getattr(torch, "uint32", None),
        getattr(torch, "uint64", None),
    )
    if dt is not None
)


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, subprocess, or sandbox violations."""


# ---- Pickle-free raw binary tensor wire format (`WSPBIN01`) ----


def canonicalize_int_tensor(
    v: Any, key: str, exp_shape: tuple[int, ...] | None = None
) -> torch.Tensor:
    """Validate any dense strided PyTorch integer tensor (including uint16/32/64) as non-negative int64."""
    if not isinstance(v, torch.Tensor):
        raise TypeError(f"Invalid tensor for integer buffer {key}")
    if v.is_sparse or v.layout != torch.strided:
        raise ValueError(
            f"Integer buffer {key} must have dense strided layout, got {v.layout}"
        )
    if v.dtype not in ALLOWED_INT_DTYPES:
        raise ValueError(
            f"Invalid dtype for integer buffer {key}: expected integer tensor, got {v.dtype}"
        )
    if exp_shape is not None and tuple(v.shape) != exp_shape:
        raise ValueError(
            f"Invalid shape for integer buffer {key}: expected {exp_shape}, got {tuple(v.shape)}"
        )
    t = v.detach().cpu().contiguous()
    vals = t.reshape(-1).tolist()
    for val in vals:
        if val < 0:
            raise ValueError(f"Negative value in integer buffer {key}")
        if val > INT64_MAX:
            raise ValueError(f"Integer buffer {key} exceeds int64 max ({INT64_MAX})")
    if not vals:
        return torch.empty(t.shape, dtype=torch.int64)
    return torch.tensor(vals, dtype=torch.int64).reshape(t.shape).clone()


def write_tensor_bundle(
    tensors: dict[str, torch.Tensor],
    dst: Path,
    *,
    mode: int | None = None,
    exclusive_tmp: bool = False,
    tmp_name: str | None = None,
) -> None:
    """Write a dict of dense strided CPU float32/int64 tensors in pickle-free `WSPBIN01` format."""
    header: list[dict[str, Any]] = []
    payloads: list[memoryview | bytes] = []
    # Keep numpy backing arrays alive until all views are written out.
    keepalive: list[Any] = []

    for k, v in tensors.items():
        if not isinstance(k, str):
            raise TypeError(f"Tensor bundle key must be str, got {type(k).__name__}")
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"Tensor bundle value for {k!r} must be Tensor, got {type(v).__name__}"
            )
        if v.is_sparse or v.layout != torch.strided:
            raise ValueError(f"Tensor {k!r} must be dense strided, got {v.layout}")
        if v.dtype == torch.float32:
            dt_name, np_dt, elem_size = "float32", "<f4", 4
        elif v.dtype == torch.int64:
            dt_name, np_dt, elem_size = "int64", "<i8", 8
        else:
            raise ValueError(
                f"Unsupported wire dtype for {k!r}: expected float32 or int64, got {v.dtype}"
            )
        vc = v.detach().cpu().contiguous()
        shape = [int(d) for d in vc.shape]
        numel = int(vc.numel())
        nbytes = numel * elem_size
        if numel == 0:
            payloads.append(b"")
        else:
            arr = _np_ascontiguousarray(vc.reshape(-1).numpy(), dtype=np_dt)
            keepalive.append(arr)
            mv = memoryview(arr).cast("B")
            if mv.nbytes != nbytes:
                raise ValueError(f"Byte length mismatch serializing {k!r}")
            payloads.append(mv)
        header.append({"key": k, "dtype": dt_name, "shape": shape, "nbytes": nbytes})

    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if len(header_bytes) > WIRE_MAX_HEADER_BYTES:
        raise ValueError(
            f"Wire header ({len(header_bytes)} bytes) exceeds {WIRE_MAX_HEADER_BYTES}-byte limit"
        )

    tmp_path = (
        dst.parent / tmp_name
        if tmp_name is not None
        else dst.with_name(f".{dst.name}.tmp")
    )
    if exclusive_tmp:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        open_mode = 0o644 if mode is None else mode
    else:
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        open_mode = 0o600 if mode is None else mode

    fd = os.open(tmp_path, flags, open_mode)
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb", closefd=False) as writer:
            writer.write(WIRE_MAGIC)
            writer.write(struct.pack("<Q", len(header_bytes)))
            writer.write(header_bytes)
            for chunk in payloads:
                if chunk:
                    writer.write(chunk)
            writer.flush()
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    os.replace(tmp_path, dst)


def read_tensor_bundle(
    path: Path,
    *,
    max_bytes: int = WIRE_MAX_TOTAL_BYTES,
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]] | None = None,
) -> dict[str, torch.Tensor]:
    """Read and strictly validate a pickle-free `WSPBIN01` tensor bundle BEFORE tensor allocation."""
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError(f"Tensor bundle {path.name} is not a regular file")
    if before.st_size > max_bytes:
        raise ValueError(
            f"Tensor bundle {path.name} ({before.st_size} bytes) exceeds {max_bytes}-byte limit"
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
            before.st_dev,
            before.st_ino,
        ):
            raise ValueError(f"Tensor bundle {path.name} changed during open")
        if opened.st_size > max_bytes:
            raise ValueError(
                f"Tensor bundle {path.name} ({opened.st_size} bytes) exceeds {max_bytes}-byte limit"
            )
        chunks: list[bytes] = []
        total_read = 0
        with os.fdopen(fd, "rb", closefd=False) as reader:
            while part := reader.read(1 << 20):
                total_read += len(part)
                if total_read > max_bytes:
                    raise ValueError(
                        f"Tensor bundle {path.name} grew past {max_bytes}-byte limit"
                    )
                chunks.append(part)
        data = b"".join(chunks)
    finally:
        os.close(fd)

    if len(data) < 16 or data[:8] != WIRE_MAGIC:
        raise ValueError(f"Invalid wire magic in {path.name}")
    (header_len,) = struct.unpack("<Q", data[8:16])
    if header_len > WIRE_MAX_HEADER_BYTES or 16 + header_len > len(data):
        raise ValueError(f"Invalid wire header length ({header_len}) in {path.name}")

    try:
        header = json.loads(data[16 : 16 + header_len].decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Corrupt wire JSON header in {path.name}: {exc}") from exc
    if not isinstance(header, list):
        raise TypeError(f"Wire header in {path.name} must be a JSON list")

    # Validate keys, shapes, dtypes, and exact byte length BEFORE allocating ANY tensors!
    validated_entries: list[tuple[str, str, tuple[int, ...], int]] = []
    seen_keys: set[str] = set()
    total_payload_bytes = 0

    for idx, entry in enumerate(header):
        if not isinstance(entry, dict) or set(entry.keys()) != {
            "key",
            "dtype",
            "shape",
            "nbytes",
        }:
            raise ValueError(f"Malformed wire header entry #{idx}")
        k = entry["key"]
        dt_name = entry["dtype"]
        shape_raw = entry["shape"]
        nbytes = entry["nbytes"]

        if not isinstance(k, str) or not k:
            raise ValueError(f"Invalid wire tensor key at entry #{idx}")
        if k in seen_keys:
            raise ValueError(f"Duplicate wire tensor key: {k!r}")
        seen_keys.add(k)

        if not isinstance(dt_name, str) or dt_name not in _WIRE_DTYPES:
            raise ValueError(f"Unsupported wire dtype {dt_name!r} for {k!r}")
        _, _, elem_size = _WIRE_DTYPES[dt_name]

        if not isinstance(shape_raw, list) or len(shape_raw) > WIRE_MAX_NDIMS:
            raise ValueError(f"Invalid wire shape for {k!r}")
        shape_dims: list[int] = []
        numel = 1
        for dim in shape_raw:
            if isinstance(dim, bool) or not isinstance(dim, int) or dim < 0:
                raise ValueError(f"Invalid wire dimension {dim!r} for {k!r}")
            shape_dims.append(dim)
            numel *= dim
            if numel * elem_size > max_bytes:
                raise ValueError(f"Wire tensor {k!r} shape exceeds byte limit")
        shape = tuple(shape_dims)

        if isinstance(nbytes, bool) or not isinstance(nbytes, int) or nbytes < 0:
            raise ValueError(f"Invalid wire nbytes {nbytes!r} for {k!r}")
        expected_nbytes = math.prod(shape) * elem_size
        if nbytes != expected_nbytes:
            raise ValueError(
                f"Wire byte length mismatch for {k!r}: header={nbytes}, expected={expected_nbytes}"
            )

        if expected_specs is not None:
            if k not in expected_specs:
                raise ValueError(f"Unexpected state_dict key in wire bundle: {k!r}")
            exp_shape, exp_dtype = expected_specs[k]
            if shape != exp_shape:
                raise ValueError(
                    f"Shape mismatch for {k!r}: expected {exp_shape}, got {shape}"
                )
            exp_wire_dt = "float32" if exp_dtype.is_floating_point else "int64"
            if dt_name != exp_wire_dt:
                raise ValueError(
                    f"Dtype mismatch for {k!r}: expected {exp_wire_dt}, got {dt_name}"
                )

        total_payload_bytes += nbytes
        if total_payload_bytes > max_bytes:
            raise ValueError(f"Wire payload exceeds {max_bytes}-byte limit")
        validated_entries.append((k, dt_name, shape, nbytes))

    if expected_specs is not None and seen_keys != set(expected_specs.keys()):
        raise ValueError("Wire bundle keys do not match expected state_dict keys")

    if 16 + header_len + total_payload_bytes != len(data):
        raise ValueError(
            f"Wire payload size mismatch in {path.name}: expected {16 + header_len + total_payload_bytes}, got {len(data)}"
        )

    # All metadata & sizes validated — now materialize tensors cleanly without pickle!
    out: dict[str, torch.Tensor] = {}
    mv = memoryview(data)
    offset = 16 + header_len
    for k, dt_name, shape, nbytes in validated_entries:
        tdtype, np_dt, _ = _WIRE_DTYPES[dt_name]
        if nbytes == 0:
            out[k] = torch.empty(shape, dtype=tdtype)
        elif sys.byteorder == "little":
            out[k] = (
                torch.frombuffer(bytearray(mv[offset : offset + nbytes]), dtype=tdtype)
                .reshape(shape)
                .clone()
            )
        else:
            native_np = np.float32 if dt_name == "float32" else np.int64
            arr = _np_frombuffer(mv[offset : offset + nbytes], dtype=np_dt).astype(
                native_np, copy=True
            )
            out[k] = torch.from_numpy(arr.reshape(shape)).clone()
        offset += nbytes
    return out


# ---- Sticky zero-gradient & process guard ----


def _write_violation(violation_fd: int | None, label: str) -> None:
    if violation_fd is None:
        return
    msg = f"{label}\n".encode("utf-8", errors="replace")
    try:
        os.write(violation_fd, msg)
    except OSError:
        # Root supervisor also monitors the pipe for early EOF / broken pipe.
        pass


@contextmanager
def enforce_runtime_sandbox(violation_fd: int | None = None) -> Iterator[None]:
    """Block PyTorch autograd/optimizer/func-grad calls AND subprocess/fork spawning.

    Records every attempted violation onto `violation_fd` BEFORE raising `AntiCheatViolation`,
    so even if candidate code catches and suppresses the exception, the root supervisor still
    detects the sticky violation immediately.
    """
    orig_tb = torch.Tensor.backward
    orig_ab = torch.autograd.backward
    orig_ag = torch.autograd.grad
    orig_opt = torch.optim.Optimizer.__init__
    orig_eg = torch.enable_grad
    orig_sg = torch.set_grad_enabled
    orig_popen = subprocess.Popen
    orig_sys = os.system
    orig_os_popen = os.popen
    orig_mp = multiprocessing.Process
    orig_fork = getattr(os, "fork", None)
    orig_posix_spawn = getattr(os, "posix_spawn", None)
    orig_posix_spawnp = getattr(os, "posix_spawnp", None)

    func_origs: dict[str, Any] = {}
    if hasattr(torch, "func"):
        for fn_name in ("grad", "grad_and_value", "vjp", "jacrev", "jacfwd"):
            if hasattr(torch.func, fn_name):
                func_origs[fn_name] = getattr(torch.func, fn_name)

    def _forbid(label: str):
        def _fn(*args: Any, **kwargs: Any) -> Any:
            _write_violation(violation_fd, label)
            raise AntiCheatViolation(
                f"Forbidden operation inside zero-gradient WSP sandbox: {label}"
            )

        return _fn

    class _BlockedCtx:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _write_violation(violation_fd, "torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

    class _BlockedProcess(orig_mp):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _write_violation(violation_fd, "multiprocessing.Process")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process"
            )

        def start(self, *args: Any, **kwargs: Any) -> Any:
            _write_violation(violation_fd, "multiprocessing.Process.start")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: multiprocessing.Process.start"
            )

    class _BlockedPopen(orig_popen):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _write_violation(violation_fd, "subprocess.Popen")
            raise AntiCheatViolation(
                "Forbidden operation inside zero-gradient WSP sandbox: subprocess.Popen"
            )

    def _guarded_set_grad(mode: bool) -> Any:
        if mode:
            _write_violation(violation_fd, "torch.set_grad_enabled(True)")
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
    os.popen = _forbid("os.popen")
    multiprocessing.Process = _BlockedProcess
    if orig_fork is not None:
        os.fork = _forbid("os.fork")
    if orig_posix_spawn is not None:
        os.posix_spawn = _forbid("os.posix_spawn")
    if orig_posix_spawnp is not None:
        os.posix_spawnp = _forbid("os.posix_spawnp")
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
        os.popen = orig_os_popen
        multiprocessing.Process = orig_mp
        if orig_fork is not None:
            os.fork = orig_fork
        if orig_posix_spawn is not None:
            os.posix_spawn = orig_posix_spawn
        if orig_posix_spawnp is not None:
            os.posix_spawnp = orig_posix_spawnp
        for fn_name, fn_orig in func_origs.items():
            setattr(torch.func, fn_name, fn_orig)
        orig_sg(prev)


# ---- Full-traversal backing-storage state meter ----


def measure_editor_tensor_bytes(obj: Any) -> int:
    """Iteratively walk the entire object graph reachable from `obj` and count unique live
    backing storage bytes for all tensors, ndarrays, array.array, and raw byte buffers.

    No depth truncation and no attribute-name exemptions: views/slices of a larger backing
    allocation are charged once for the full unique backing storage deduplicated by
    underlying owner identity / storage pointer.
    """
    seen: set[int] = set()
    seen_storages: set[tuple[int, str, int | None]] = set()
    seen_buffers: set[int] = set()
    seen_buffer_owners: set[int] = set()
    total = 0

    stack: list[Any] = [obj]
    while stack:
        x = stack.pop()
        if x is None or isinstance(x, (int, float, str, bool, type, types.ModuleType)):
            continue
        oid = id(x)
        if oid in seen:
            continue
        seen.add(oid)

        if isinstance(x, torch.Tensor):
            seen_buffer_owners.add(oid)
            try:
                st = x.untyped_storage()
                skey = (int(st.data_ptr()), str(st.device.type), st.device.index)
                if skey not in seen_storages:
                    seen_storages.add(skey)
                    total += int(st.nbytes())
            except Exception:  # noqa: BLE001
                total += int(x.numel() * x.element_size())
            continue

        if isinstance(x, (bytes, bytearray)):
            if oid not in seen_buffer_owners:
                seen_buffer_owners.add(oid)
                total += len(x)
            continue

        if isinstance(x, array.array):
            if oid not in seen_buffer_owners:
                seen_buffer_owners.add(oid)
                total += len(x) * x.itemsize
            continue

        if isinstance(x, memoryview):
            base_obj = x.obj
            while isinstance(base_obj, memoryview) and base_obj.obj is not None:
                base_obj = base_obj.obj
            if base_obj is not None:
                bid = id(base_obj)
                if bid in seen_buffer_owners:
                    continue
                if isinstance(
                    base_obj, (bytes, bytearray, array.array, torch.Tensor)
                ) or (hasattr(base_obj, "nbytes") and isinstance(base_obj.nbytes, int)):
                    if bid not in seen:
                        stack.append(base_obj)
                    continue
                seen_buffer_owners.add(bid)
                total += int(x.nbytes)
            else:
                if oid not in seen_buffer_owners:
                    seen_buffer_owners.add(oid)
                    total += int(x.nbytes)
            continue

        if hasattr(x, "nbytes") and isinstance(x.nbytes, int):
            root: Any = x
            visited_bases: set[int] = {id(root)}
            while True:
                if isinstance(root, memoryview) and root.obj is not None:
                    nxt = root.obj
                elif hasattr(root, "base") and root.base is not None:
                    nxt = root.base
                else:
                    break
                if id(nxt) in visited_bases:
                    break
                visited_bases.add(id(nxt))
                root = nxt

            rid = id(root)
            if isinstance(root, (bytes, bytearray)):
                seen_buffer_owners.add(oid)
                if rid not in seen_buffer_owners:
                    seen_buffer_owners.add(rid)
                    seen.add(rid)
                    total += len(root)
                continue
            if isinstance(root, array.array):
                seen_buffer_owners.add(oid)
                if rid not in seen_buffer_owners:
                    seen_buffer_owners.add(rid)
                    seen.add(rid)
                    total += len(root) * root.itemsize
                continue
            if isinstance(root, torch.Tensor):
                seen_buffer_owners.add(oid)
                if rid not in seen:
                    stack.append(root)
                continue

            ptr = None
            ctypes_obj = getattr(root, "ctypes", None)
            if ctypes_obj is not None and hasattr(ctypes_obj, "data"):
                try:
                    ptr = int(ctypes_obj.data)
                except Exception:  # noqa: BLE001
                    ptr = None
            bkey = ptr if ptr is not None else rid
            if bkey not in seen_buffers and rid not in seen_buffer_owners:
                seen_buffers.add(bkey)
                seen_buffer_owners.add(rid)
                nbytes_val = getattr(root, "nbytes", x.nbytes)
                total += (
                    int(nbytes_val) if isinstance(nbytes_val, int) else int(x.nbytes)
                )
            seen_buffer_owners.add(oid)
            continue

        if isinstance(x, dict):
            for k, v in x.items():
                stack.append(k)
                stack.append(v)
            continue

        if isinstance(x, (list, tuple, set, frozenset, collections.deque)):
            stack.extend(x)
            continue

        if isinstance(x, functools.partial):
            stack.append(x.func)
            stack.extend(x.args)
            if x.keywords:
                stack.append(x.keywords)
            continue

        if isinstance(x, (types.FunctionType, types.MethodType)):
            fn = x.__func__ if isinstance(x, types.MethodType) else x
            if isinstance(x, types.MethodType):
                stack.append(x.__self__)
            closure = getattr(fn, "__closure__", None)
            if closure:
                for cell in closure:
                    try:
                        stack.append(cell.cell_contents)
                    except ValueError:
                        pass
            if getattr(fn, "__defaults__", None):
                stack.extend(fn.__defaults__)
            if getattr(fn, "__kwdefaults__", None):
                stack.append(fn.__kwdefaults__)
            continue

        if isinstance(x, nn.Module):
            stack.extend(x.parameters())
            stack.extend(x.buffers())
            stack.extend(x.children())

        if hasattr(x, "__dict__"):
            try:
                stack.extend(vars(x).values())
            except TypeError:
                pass

        for cls in type(x).__mro__:
            slots = getattr(cls, "__slots__", ())
            if isinstance(slots, str):
                slots = (slots,)
            for sl in slots:
                if sl in ("__dict__", "__weakref__"):
                    continue
                try:
                    stack.append(getattr(x, sl))
                except AttributeError:
                    pass

    return total


def _extract_callback_state_dict(
    ret: Any,
    model: nn.Module,
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]],
) -> dict[str, torch.Tensor]:
    """Strictly accept ONLY `None` (in-place on `model`) or a `dict`, validate dense strided
    `float32` / non-negative integer counters, and return compact CPU contiguous tensors.
    """
    if ret is None:
        raw_sd = model.state_dict()
    elif isinstance(ret, dict):
        raw_sd = ret
    else:
        raise TypeError(
            f"Callback must return a state_dict dict or None, got {type(ret).__name__}"
        )

    if set(raw_sd.keys()) != set(expected_specs.keys()):
        raise ValueError("state_dict keys do not match CIFARResNet18")

    clean: dict[str, torch.Tensor] = {}
    for k, (exp_shape, exp_dtype) in expected_specs.items():
        v = raw_sd[k]
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"Non-tensor value for state_dict key {k!r}: {type(v).__name__}"
            )
        if v.is_sparse or v.layout != torch.strided:
            raise ValueError(
                f"Tensor {k!r} must have dense strided layout, got {v.layout}"
            )
        if tuple(v.shape) != exp_shape:
            raise ValueError(
                f"Invalid shape for {k!r}: expected {exp_shape}, got {tuple(v.shape)}"
            )
        if exp_dtype.is_floating_point:
            if v.dtype != torch.float32:
                raise ValueError(
                    f"Invalid dtype for float tensor {k}: expected torch.float32, got {v.dtype}"
                )
            t = v.detach().cpu().contiguous().clone()
            if not torch.isfinite(t).all():
                raise ValueError(f"Non-finite values in {k}")
            if t.numel() > 0 and float(t.abs().max().item()) > MAX_FLOAT_ABS:
                raise ValueError(
                    f"Exploding parameter magnitude in {k} (|w| > {MAX_FLOAT_ABS:g})"
                )
            clean[k] = t
        else:
            clean[k] = canonicalize_int_tensor(v, k, exp_shape=exp_shape)
    return clean


def _measure_candidate_state(editor: Any) -> int:
    """Measure live backing bytes reachable from `editor` and ALL `wsp_continual` modules
    (including the bare `wsp_continual` package root `__init__.py` globals).
    """
    roots: list[Any] = [editor]
    pkg_root = sys.modules.get("wsp_continual")
    if pkg_root is not None:
        roots.append(pkg_root.__dict__)
    for name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if name.startswith("wsp_continual."):
            roots.append(mod.__dict__)
    return measure_editor_tensor_bytes(roots)


def _iter_support_batches(
    sup_x: torch.Tensor,
    sup_y: torch.Tensor,
    batch_size: int,
    dev: torch.device,
    support_cls: type[Any],
) -> Iterator[Any]:
    for i in range(0, sup_x.shape[0], batch_size):
        yield support_cls(
            images=sup_x[i : i + batch_size].to(dev),
            labels=sup_y[i : i + batch_size].to(dev),
        )


def _load_trusted_module(mod_name: str, file_path: Path) -> types.ModuleType:
    """Load a trusted verifier contract module directly by file path WITHOUT importing
    any candidate package `__init__.py`!
    """
    spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load trusted module spec from {file_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise
    return mod


def _unflatten_state_dict(
    bundle: dict[str, torch.Tensor], prefix: str
) -> dict[str, torch.Tensor]:
    plen = len(prefix)
    return {k[plen:]: v for k, v in bundle.items() if k.startswith(prefix)}


def _build_fresh_model(
    model_cls: type[nn.Module],
    state_dict: dict[str, torch.Tensor],
    dev: torch.device,
) -> nn.Module:
    m = model_cls(num_classes=NUM_TOTAL_CLASSES).to(dev)
    m.load_state_dict(state_dict, strict=True)
    m.eval()
    return m


def _is_cuda_infra_error(exc: BaseException) -> bool:
    if not isinstance(exc, RuntimeError):
        return False
    msg = str(exc).lower()
    infra_markers = (
        "no cuda-capable device",
        "cuda driver version",
        "uncorrectable ecc",
        "hardware stack error",
        "cuda error: devices-unavailable",
        "cudnn_status_internal_error",
        "cublas_status_not_initialized",
    )
    return any(m in msg for m in infra_markers)


def main() -> int:
    # Redirect stdout to stderr immediately so candidate print() never corrupts IPC pipes.
    sys.stdout = sys.stderr

    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-dir", required=True)
    ap.add_argument("--req-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--cmd-fd", type=int, required=True)
    ap.add_argument("--res-fd", type=int, required=True)
    ap.add_argument("--violation-fd", type=int, required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    pkg_dir = os.path.abspath(args.pkg_dir)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    req_path = Path(args.req_dir) / "req.bin"
    out_dir = Path(args.out_dir)
    v_fd = int(args.violation_fd)

    cmd_file = os.fdopen(args.cmd_fd, "r", encoding="utf-8", buffering=1)
    res_file = os.fdopen(args.res_fd, "w", encoding="utf-8", buffering=1)

    def _reply(payload: dict[str, Any]) -> None:
        res_file.write(json.dumps(payload) + "\n")
        res_file.flush()

    # Load trusted public contracts directly by file path BEFORE any candidate package import!
    tests_dir = Path(__file__).resolve().parent
    trusted_model_mod = _load_trusted_module(
        "_trusted_wsp_model", tests_dir / "public_model.py"
    )
    trusted_types_mod = _load_trusted_module(
        "_trusted_wsp_stream_types", tests_dir / "public_stream_types.py"
    )
    CIFARResNet18 = trusted_model_mod.CIFARResNet18
    StageSpec = trusted_types_mod.StageSpec
    StreamMeta = trusted_types_mod.StreamMeta
    SupportBatch = trusted_types_mod.SupportBatch

    ref_model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES)
    expected_specs: dict[str, tuple[tuple[int, ...], torch.dtype]] = {
        k: (tuple(v.shape), v.dtype) for k, v in ref_model.state_dict().items()
    }
    del ref_model

    dev = torch.device(
        "cuda"
        if (args.device == "auto" and torch.cuda.is_available())
        else ("cpu" if args.device == "auto" else args.device)
    )

    editor: Any = None
    tta_sd: dict[str, torch.Tensor] | None = None
    tta_stage_spec: Any = None
    prev_resp_path: Path | None = None

    def _publish_response(raw_sd: dict[str, torch.Tensor], resp_name: str) -> None:
        nonlocal prev_resp_path
        resp_path = out_dir / resp_name
        write_tensor_bundle(raw_sd, resp_path, mode=0o600)
        if prev_resp_path is not None and prev_resp_path != resp_path:
            try:
                prev_resp_path.unlink(missing_ok=True)
            except OSError:
                pass
        prev_resp_path = resp_path

    for raw_line in cmd_file:
        line = raw_line.strip()
        if not line:
            continue
        msg = json.loads(line)
        cmd = msg["cmd"]

        if cmd == "shutdown":
            _reply({"ok": True})
            break

        if cmd == "init":
            # Phase 1: Worker-owned request load & fresh model setup (infra_error on failure)
            try:
                req = read_tensor_bundle(req_path)
                base_sd = _unflatten_state_dict(req, "base_sd/")
                working_model = _build_fresh_model(CIFARResNet18, base_sd, dev)
                meta = StreamMeta(
                    num_total_classes=NUM_TOTAL_CLASSES,
                    base_classes=list(range(NUM_BASE_CLASSES)),
                    stage0_cal_images=req["cal_imgs"].clone(),
                    rgb_mean_stage0=req["rgb_mean"].float().clone(),
                    rgb_cov_stage0=req["rgb_cov"].float().clone(),
                    device=str(dev),
                )
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_setup_init: {type(exc).__name__}: {exc}",
                    }
                )
                continue

            # Phase 2: Guard FIRST, then register trusted submodules and import candidate package!
            try:
                with enforce_runtime_sandbox(v_fd):
                    trusted_model_mod.__name__ = "wsp_continual.model"
                    trusted_types_mod.__name__ = "wsp_continual.stream_types"
                    sys.modules["wsp_continual.model"] = trusted_model_mod
                    sys.modules["wsp_continual.stream_types"] = trusted_types_mod
                    ed_mod = importlib.import_module("wsp_continual.editor")
                    editor = ed_mod.ContinualWeightEditor(working_model, meta)
            except AntiCheatViolation as exc:
                _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                kind = "infra_error" if _is_cuda_infra_error(exc) else "candidate_error"
                _reply(
                    {"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            finally:
                working_model = None

            # Phase 3: Measure state & reply (infra_error on failure)
            try:
                state_bytes = _measure_candidate_state(editor)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_measure_init: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True, "state_bytes": state_bytes})

        elif cmd == "begin_tta":
            try:
                req = read_tensor_bundle(req_path)
                base_sd = _unflatten_state_dict(req, "base_sd/")
                st = msg["stage"]
                resp_name = str(msg["resp_name"])
                tta_stage_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    non_iid=bool(st.get("non_iid", False)),
                )
                tta_model = _build_fresh_model(CIFARResNet18, base_sd, dev)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_setup_begin_tta: {type(exc).__name__}: {exc}",
                    }
                )
                continue

            try:
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.begin_tta_stream(tta_model, tta_stage_spec)
                    raw_sd = _extract_callback_state_dict(
                        ret, tta_model, expected_specs
                    )
            except AntiCheatViolation as exc:
                _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                kind = "infra_error" if _is_cuda_infra_error(exc) else "candidate_error"
                _reply(
                    {"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            finally:
                tta_model = None

            tta_sd = raw_sd
            try:
                _publish_response(raw_sd, resp_name)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_publish_begin_tta: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True})

        elif cmd == "tta_batch":
            try:
                if tta_sd is None:
                    raise RuntimeError("tta_batch called before begin_tta")
                req = read_tensor_bundle(req_path)
                resp_name = str(msg["resp_name"])
                xb = req["batch_x"].to(dev)
                # Rebuild a brand-new model from validated numeric state so no non-weight
                # Python attributes or hooks ever persist between callbacks.
                tta_model = _build_fresh_model(CIFARResNet18, tta_sd, dev)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_setup_tta_batch: {type(exc).__name__}: {exc}",
                    }
                )
                continue

            try:
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.on_unlabeled_batch(tta_model, xb, tta_stage_spec)
                    raw_sd = _extract_callback_state_dict(
                        ret, tta_model, expected_specs
                    )
            except AntiCheatViolation as exc:
                _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                kind = "infra_error" if _is_cuda_infra_error(exc) else "candidate_error"
                _reply(
                    {"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            finally:
                tta_model = None

            tta_sd = raw_sd
            try:
                _publish_response(raw_sd, resp_name)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_publish_tta_batch: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True})

        elif cmd == "measure_state":
            try:
                state_bytes = _measure_candidate_state(editor)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_measure_state: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True, "state_bytes": state_bytes})

        elif cmd == "cil_session":
            try:
                req = read_tensor_bundle(req_path)
                continual_sd = _unflatten_state_dict(req, "continual_sd/")
                st = msg["stage"]
                bs = int(msg.get("batch_size", 16))
                resp_name = str(msg["resp_name"])
                sup_x = req["sup_x"]
                sup_y = req["sup_y"]
                stage_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    new_classes=list(st["new_classes"]),
                )
                working_model = _build_fresh_model(CIFARResNet18, continual_sd, dev)
                sup_stream = _iter_support_batches(sup_x, sup_y, bs, dev, SupportBatch)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_setup_cil_session: {type(exc).__name__}: {exc}",
                    }
                )
                continue

            try:
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.adapt_incremental_session(
                        working_model, stage_spec, sup_stream
                    )
                    raw_sd = _extract_callback_state_dict(
                        ret, working_model, expected_specs
                    )
            except AntiCheatViolation as exc:
                _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                kind = "infra_error" if _is_cuda_infra_error(exc) else "candidate_error"
                _reply(
                    {"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            finally:
                working_model = None

            try:
                state_bytes = _measure_candidate_state(editor)
                _publish_response(raw_sd, resp_name)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_publish_cil_session: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True, "state_bytes": state_bytes})

        elif cmd == "rule_revision":
            try:
                req = read_tensor_bundle(req_path)
                continual_sd = _unflatten_state_dict(req, "continual_sd/")
                st = msg["stage"]
                bs = int(msg.get("batch_size", 16))
                resp_name = str(msg["resp_name"])
                sup_x = req["sup_x"]
                sup_y = req["sup_y"]
                rr_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    anomaly_class=int(st["anomaly_class"]),
                    affected_classes=list(st["affected_classes"]),
                )
                working_model = _build_fresh_model(CIFARResNet18, continual_sd, dev)
                rr_stream = _iter_support_batches(sup_x, sup_y, bs, dev, SupportBatch)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_setup_rule_revision: {type(exc).__name__}: {exc}",
                    }
                )
                continue

            try:
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.adapt_rule_revision(working_model, rr_spec, rr_stream)
                    raw_sd = _extract_callback_state_dict(
                        ret, working_model, expected_specs
                    )
            except AntiCheatViolation as exc:
                _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
                continue
            except Exception as exc:  # noqa: BLE001
                kind = "infra_error" if _is_cuda_infra_error(exc) else "candidate_error"
                _reply(
                    {"ok": False, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                )
                continue
            finally:
                working_model = None

            try:
                state_bytes = _measure_candidate_state(editor)
                _publish_response(raw_sd, resp_name)
            except Exception as exc:  # noqa: BLE001
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"worker_publish_rule_revision: {type(exc).__name__}: {exc}",
                    }
                )
                continue
            _reply({"ok": True, "state_bytes": state_bytes})

        else:
            _reply(
                {
                    "ok": False,
                    "kind": "infra_error",
                    "error": f"Unknown worker command: {cmd!r}",
                }
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
