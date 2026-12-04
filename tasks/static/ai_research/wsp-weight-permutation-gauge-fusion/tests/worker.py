"""Unprivileged candidate execution worker for wsp-weight-permutation-gauge-fusion.

Runs as `evaluser` (uid 61873) with access ONLY to:
  - the staged read-only candidate package (`--pkg-root`),
  - approved read-only public inputs (`--public-data-dir`, e.g. `/app/data`),
  - its private output directory (`--out`),
  - an inherited write-only violation pipe fd (`WSP_VIOLATION_FD`).

Exit codes:
  0: Candidate returned a tensor dict saved to `<out>/candidate_state.pt`.
  2: Candidate error (anti-cheat violation, import error, runtime error, or non-tensor return),
     described in `<out>/worker_error.json`.
  1: Worker infrastructure error (broken environment or missing trusted inputs).
"""

from __future__ import annotations

import argparse
import copy
import importlib
import importlib.util
import json
import multiprocessing
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import torch
from torch import nn

CLASS_SUBSETS: list[list[int]] = [
    list(range(40)),
    list(range(20, 60)),
    list(range(40, 80)),
    list(range(60, 100)),
]
MAX_VIOLATION_PIPE_BYTES = 4096


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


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

    class _BlockedEnableGrad:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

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
    multiprocessing.Process = _forbid("multiprocessing.Process")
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
    (out_dir / "worker_error.json").write_text(
        json.dumps({"kind": kind, "message": message}, indent=2),
        encoding="utf-8",
    )


def _extract_raw_tensor_dict(candidate: Any) -> dict[str, torch.Tensor]:
    """Extract raw tensors without altering dtypes so root verify.py validates exact dtypes."""
    if not isinstance(candidate, dict):
        raise TypeError(
            f"align_and_fuse must return a state_dict dict, got {type(candidate).__name__}"
        )
    raw: dict[str, torch.Tensor] = {}
    for k, v in candidate.items():
        if not isinstance(k, str):
            raise TypeError(f"state_dict key must be str, got {type(k).__name__}")
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"state_dict value for {k!r} must be torch.Tensor, got {type(v).__name__}"
            )
        # Strip any custom Tensor subclass while preserving exact raw dtype, shape, and values.
        raw[k] = v.detach().cpu().as_subclass(torch.Tensor).clone()
    return raw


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
        return 1
    try:
        violation_fd = int(fd_str)
    except ValueError:
        print(f"Invalid WSP_VIOLATION_FD: {fd_str!r}", file=sys.stderr)
        return 1

    try:
        dev = torch.device(
            "cuda"
            if (args.device == "auto" and torch.cuda.is_available())
            else ("cpu" if args.device == "auto" else args.device)
        )
        pub_mod = _load_trusted_public_model(args.public_model)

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
        return 1

    t0 = time.monotonic()
    exit_code = 0
    raw_tensors: dict[str, torch.Tensor] | None = None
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
            raw_tensors = _extract_raw_tensor_dict(raw_out)
    except AntiCheatViolation as exc:
        _write_error(out_dir, "anticheat", str(exc))
        exit_code = 2
    except BaseException as exc:  # noqa: BLE001 - catch candidate errors including SystemExit
        _write_error(out_dir, "fuser_error", f"{type(exc).__name__}: {exc}")
        exit_code = 2
    finally:
        try:
            os.close(violation_fd)
        except OSError:
            pass

    if exit_code == 0 and raw_tensors is not None:
        torch.save(raw_tensors, out_dir / "candidate_state.pt")
        (out_dir / "worker_meta.json").write_text(
            json.dumps({"elapsed_sec": elapsed}, indent=2),
            encoding="utf-8",
        )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
