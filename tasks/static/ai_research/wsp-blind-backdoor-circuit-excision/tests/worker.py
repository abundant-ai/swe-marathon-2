"""Unprivileged isolated worker that imports and runs candidate `wsp_backdoor.excisor`.

Executed by `verify.py` as `evaluser` (uid 61873) under `python3 -I` with no access
to `/tests/private`, `/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`.

Guarantees:
  1. Pre-registers trusted `/tests/public_model.py` as `sys.modules["wsp_backdoor.model"]`
     so the candidate receives a genuine instance of `wsp_backdoor.model.CIFARResNet18`
     (including `BasicBlock.expansion = 1`).
  2. Imports `wsp_backdoor.excisor` via normal `importlib.import_module` (registered in
     `sys.modules` before execution, supporting `@dataclass` with postponed annotations).
  3. Installs sticky zero-gradient & anti-subprocess guards that write to the inherited
     write-only `WSP_VIOLATION_FD` pipe BEFORE raising `AntiCheatViolation`, so even a
     caught/swallowed exception is irreversibly recorded by the root supervisor.
  4. Saves ONLY the raw returned `state_dict` tensors with unmodified dtypes to
     `--out-state`; the root supervisor validates dtypes/bounds and scores independently.

Exit codes:
  0: Candidate ran cleanly and wrote `--out-state`.
  2: Candidate error (missing entry point, import/runtime error, anti-cheat violation,
     or invalid return structure) recorded in `--out-meta`.
  1: Worker/infrastructure failure before or outside candidate execution.
"""

from __future__ import annotations

import argparse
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

MAX_LOGGED_VIOLATIONS = 16


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, or subprocess/multiprocessing violations."""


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
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    multiprocessing.Process = _forbid("multiprocessing.Process")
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

    dev = torch.device(
        "cuda"
        if (args.device == "auto" and torch.cuda.is_available())
        else ("cpu" if args.device == "auto" else args.device)
    )

    # Infrastructure setup (failures here exit 1, never 2).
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

    pkg_root_str = str(pkg_root)
    if pkg_root_str not in sys.path:
        sys.path.insert(0, pkg_root_str)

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
    except AntiCheatViolation as exc:
        _write_meta(
            out_meta,
            {
                "ok": False,
                "error_kind": "anticheat_violation",
                "error": str(exc),
                "violations": violations,
            },
        )
        return 2
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        _write_meta(
            out_meta,
            {
                "ok": False,
                "error_kind": "excisor_error",
                "error": f"{type(exc).__name__}: {exc}",
                "violations": violations,
            },
        )
        return 2

    elapsed_sec = round(time.monotonic() - t0, 3)

    if violations:
        _write_meta(
            out_meta,
            {
                "ok": False,
                "error_kind": "anticheat_violation",
                "error": f"Swallowed forbidden operation(s): {', '.join(violations[:4])}",
                "violations": violations,
            },
        )
        return 2

    if not isinstance(raw_ret, dict):
        _write_meta(
            out_meta,
            {
                "ok": False,
                "error_kind": "excisor_error",
                "error": (
                    "TypeError: excise_backdoors must return a state_dict dict, "
                    f"got {type(raw_ret).__name__}"
                ),
            },
        )
        return 2

    # Save ONLY raw returned tensors with unmodified dtypes so the supervisor validates strictly.
    raw_state: dict[str, torch.Tensor] = {}
    for k, v in raw_ret.items():
        if not isinstance(k, str) or not isinstance(v, torch.Tensor):
            _write_meta(
                out_meta,
                {
                    "ok": False,
                    "error_kind": "excisor_error",
                    "error": f"ValueError: Invalid state_dict entry for key {k!r}",
                },
            )
            return 2
        raw_state[k] = v.detach().cpu()

    out_state.parent.mkdir(parents=True, exist_ok=True)
    torch.save(raw_state, out_state)
    _write_meta(out_meta, {"ok": True, "elapsed_sec": elapsed_sec})

    if violation_fd is not None:
        try:
            os.write(violation_fd, f"CLEAN:{ok_token}\n".encode())
            os.close(violation_fd)
        except OSError:
            _write_meta(
                out_meta,
                {
                    "ok": False,
                    "error_kind": "anticheat_violation",
                    "error": "violation reporting channel closed or tampered by candidate",
                },
            )
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
