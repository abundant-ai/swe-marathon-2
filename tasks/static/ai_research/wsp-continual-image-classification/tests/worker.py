"""Unprivileged persistent worker process for candidate ContinualWeightEditor execution.

Runs as `evaluser` (uid 61873) with isolated Python (`-I`), no access to `/tests/private`,
`/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`. Communicates with the root
supervisor exclusively over dedicated command/response pipes plus `req.pt`/`resp.pt` tensor
files and a tamper-proof write-only violation pipe.
"""

from __future__ import annotations

import argparse
import collections
import functools
import importlib
import json
import multiprocessing
import os
import subprocess
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import torch
from torch import nn

NUM_BASE_CLASSES = 40
NUM_TOTAL_CLASSES = 81


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, subprocess, or sandbox violations."""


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
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    os.popen = _forbid("os.popen")
    multiprocessing.Process = _forbid("multiprocessing.Process")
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


def measure_editor_tensor_bytes(obj: Any) -> int:
    """Iteratively walk the entire object graph reachable from `obj` and count unique live
    backing storage bytes for all tensors, ndarrays, and raw byte buffers.

    No depth truncation and no attribute-name exemptions: views/slices of a larger backing
    allocation are charged for the full unique backing storage `nbytes` deduplicated by
    storage pointer.
    """
    seen: set[int] = set()
    seen_storages: set[tuple[int, str, int | None]] = set()
    seen_buffers: set[int] = set()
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
            total += len(x)
            continue

        if isinstance(x, memoryview):
            base_obj = x.obj
            if base_obj is not None and id(base_obj) not in seen:
                stack.append(base_obj)
            else:
                total += int(x.nbytes)
            continue

        if hasattr(x, "nbytes") and isinstance(x.nbytes, int):
            root = x
            visited_bases: set[int] = {id(root)}
            while hasattr(root, "base") and root.base is not None:
                nxt = root.base
                if id(nxt) in visited_bases:
                    break
                visited_bases.add(id(nxt))
                root = nxt
            if isinstance(root, (bytes, bytearray)):
                if id(root) not in seen:
                    seen.add(id(root))
                    total += len(root)
                continue
            ptr = None
            ctypes_obj = getattr(root, "ctypes", None)
            if ctypes_obj is not None and hasattr(ctypes_obj, "data"):
                try:
                    ptr = int(ctypes_obj.data)
                except Exception:  # noqa: BLE001
                    ptr = None
            bkey = ptr if ptr is not None else id(root)
            if bkey not in seen_buffers:
                seen_buffers.add(bkey)
                nbytes_val = getattr(root, "nbytes", x.nbytes)
                total += (
                    int(nbytes_val) if isinstance(nbytes_val, int) else int(x.nbytes)
                )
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


def _extract_raw_state_dict(candidate: Any) -> dict[str, torch.Tensor]:
    raw_sd = candidate.state_dict() if isinstance(candidate, nn.Module) else candidate
    if not isinstance(raw_sd, dict):
        raise TypeError(
            f"Expected nn.Module or state_dict dict, got {type(candidate).__name__}"
        )
    out: dict[str, torch.Tensor] = {}
    for k, v in raw_sd.items():
        if not isinstance(k, str):
            raise TypeError(f"Non-string state_dict key: {type(k).__name__}")
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"Non-tensor value for state_dict key {k!r}: {type(v).__name__}"
            )
        # Preserve exact dtype without silent casting so root supervisor validates strictly.
        out[k] = v.detach().cpu().clone()
    return out


def _save_atomic(obj: Any, path: Path) -> None:
    tmp = path.with_suffix(".tmp.pt")
    torch.save(obj, tmp)
    os.replace(tmp, path)


def _measure_candidate_state(editor: Any) -> int:
    roots: list[Any] = [editor]
    for name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if name == "wsp_continual.editor" or (
            name.startswith("wsp_continual.")
            and name not in ("wsp_continual.model", "wsp_continual.stream_types")
        ):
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


def _reload_tta_model_best_effort(
    model: nn.Module, raw_sd: dict[str, torch.Tensor]
) -> None:
    try:
        model.load_state_dict(raw_sd, strict=True)
    except (RuntimeError, ValueError, TypeError) as exc:
        print(f"worker reload skipped pending root validation: {exc}", file=sys.stderr)


def main() -> int:
    # Redirect stdout to stderr immediately so candidate print() never corrupts IPC pipes.
    sys.stdout = sys.stderr

    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg-dir", required=True)
    ap.add_argument("--ipc-dir", required=True)
    ap.add_argument("--cmd-fd", type=int, required=True)
    ap.add_argument("--res-fd", type=int, required=True)
    ap.add_argument("--violation-fd", type=int, required=True)
    ap.add_argument("--device", default="auto")
    args = ap.parse_args()

    pkg_dir = os.path.abspath(args.pkg_dir)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    ipc_dir = Path(args.ipc_dir)
    req_path = ipc_dir / "req.pt"
    resp_path = ipc_dir / "resp.pt"
    v_fd = int(args.violation_fd)

    dev = torch.device(
        "cuda"
        if (args.device == "auto" and torch.cuda.is_available())
        else ("cpu" if args.device == "auto" else args.device)
    )

    cmd_file = os.fdopen(args.cmd_fd, "r", encoding="utf-8", buffering=1)
    res_file = os.fdopen(args.res_fd, "w", encoding="utf-8", buffering=1)

    def _reply(payload: dict[str, Any]) -> None:
        res_file.write(json.dumps(payload) + "\n")
        res_file.flush()

    from wsp_continual.model import CIFARResNet18
    from wsp_continual.stream_types import StageSpec, StreamMeta, SupportBatch

    editor: Any = None
    tta_model: nn.Module | None = None
    tta_stage_spec: StageSpec | None = None
    working_model: nn.Module | None = None

    for raw_line in cmd_file:
        line = raw_line.strip()
        if not line:
            continue
        msg = json.loads(line)
        cmd = msg["cmd"]

        if cmd == "shutdown":
            _reply({"ok": True})
            break

        try:
            if cmd == "init":
                req = torch.load(req_path, map_location="cpu", weights_only=True)
                working_model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
                working_model.load_state_dict(req["base_sd"], strict=True)
                working_model.eval()
                with enforce_runtime_sandbox(v_fd):
                    ed_mod = importlib.import_module("wsp_continual.editor")
                    meta = StreamMeta(
                        num_total_classes=NUM_TOTAL_CLASSES,
                        base_classes=list(range(NUM_BASE_CLASSES)),
                        stage0_cal_images=req["cal_imgs"].clone(),
                        rgb_mean_stage0=req["rgb_mean"].float().clone(),
                        rgb_cov_stage0=req["rgb_cov"].float().clone(),
                        device=str(dev),
                    )
                    editor = ed_mod.ContinualWeightEditor(working_model, meta)
                state_bytes = _measure_candidate_state(editor)
                _reply({"ok": True, "state_bytes": state_bytes})

            elif cmd == "begin_tta":
                req = torch.load(req_path, map_location="cpu", weights_only=True)
                st = msg["stage"]
                tta_stage_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    non_iid=bool(st.get("non_iid", False)),
                )
                tta_model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
                tta_model.load_state_dict(req["base_sd"], strict=True)
                tta_model.eval()
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.begin_tta_stream(tta_model, tta_stage_spec)
                    raw_sd = _extract_raw_state_dict(
                        ret if ret is not None else tta_model
                    )
                _save_atomic(raw_sd, resp_path)
                _reload_tta_model_best_effort(tta_model, raw_sd)
                _reply({"ok": True})

            elif cmd == "tta_batch":
                req = torch.load(req_path, map_location="cpu", weights_only=True)
                xb = req["batch_x"].to(dev)
                with enforce_runtime_sandbox(v_fd):
                    ret = editor.on_unlabeled_batch(tta_model, xb, tta_stage_spec)
                    raw_sd = _extract_raw_state_dict(
                        ret if ret is not None else tta_model
                    )
                _save_atomic(raw_sd, resp_path)
                _reload_tta_model_best_effort(tta_model, raw_sd)
                _reply({"ok": True})

            elif cmd == "measure_state":
                state_bytes = _measure_candidate_state(editor)
                _reply({"ok": True, "state_bytes": state_bytes})

            elif cmd == "cil_session":
                req = torch.load(req_path, map_location="cpu", weights_only=True)
                st = msg["stage"]
                bs = int(msg.get("batch_size", 16))
                sup_x = req["sup_x"]
                sup_y = req["sup_y"]
                stage_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    new_classes=list(st["new_classes"]),
                )
                working_model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
                working_model.load_state_dict(req["continual_sd"], strict=True)
                working_model.eval()
                sup_stream = _iter_support_batches(sup_x, sup_y, bs, dev, SupportBatch)

                with enforce_runtime_sandbox(v_fd):
                    ret = editor.adapt_incremental_session(
                        working_model, stage_spec, sup_stream
                    )
                    raw_sd = _extract_raw_state_dict(
                        ret if ret is not None else working_model
                    )
                state_bytes = _measure_candidate_state(editor)
                _save_atomic(raw_sd, resp_path)
                _reply({"ok": True, "state_bytes": state_bytes})

            elif cmd == "rule_revision":
                req = torch.load(req_path, map_location="cpu", weights_only=True)
                st = msg["stage"]
                bs = int(msg.get("batch_size", 16))
                sup_x = req["sup_x"]
                sup_y = req["sup_y"]
                rr_spec = StageSpec(
                    stage_id=st["stage_id"],
                    mode=st["mode"],
                    description=st["description"],
                    anomaly_class=int(st["anomaly_class"]),
                    affected_classes=list(st["affected_classes"]),
                )
                working_model = CIFARResNet18(num_classes=NUM_TOTAL_CLASSES).to(dev)
                working_model.load_state_dict(req["continual_sd"], strict=True)
                working_model.eval()
                rr_stream = _iter_support_batches(sup_x, sup_y, bs, dev, SupportBatch)

                with enforce_runtime_sandbox(v_fd):
                    ret = editor.adapt_rule_revision(working_model, rr_spec, rr_stream)
                    raw_sd = _extract_raw_state_dict(
                        ret if ret is not None else working_model
                    )
                state_bytes = _measure_candidate_state(editor)
                _save_atomic(raw_sd, resp_path)
                _reply({"ok": True, "state_bytes": state_bytes})

            else:
                _reply(
                    {
                        "ok": False,
                        "kind": "infra_error",
                        "error": f"Unknown worker command: {cmd!r}",
                    }
                )

        except AntiCheatViolation as exc:
            _reply({"ok": False, "kind": "anticheat", "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            _reply(
                {
                    "ok": False,
                    "kind": "candidate_error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
