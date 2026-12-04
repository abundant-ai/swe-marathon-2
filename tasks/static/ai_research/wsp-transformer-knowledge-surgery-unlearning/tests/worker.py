"""Unprivileged worker subprocess that imports and runs candidate `wsp_surgery.editor`.

Security & contract properties:
  1. Runs under unprivileged uid `evaluser` (61873) with no read access to `/tests/private`,
     `/tests/verify.py`, `/tests/manifest.json`, or `/logs/verifier`.
  2. Latches every forbidden autograd / optimizer / process-spawning call onto an inherited
     write-only kernel pipe (`WSP_VIOLATION_FD`) BEFORE raising `AntiCheatViolation`, so even
     a swallowed `try/except` in candidate code cannot hide a violation from the root supervisor.
  3. Pre-registers trusted `/tests/public_model.py` as `sys.modules["wsp_surgery.model"]` so
     `apply_surgery` receives an instance of the exact documented `wsp_surgery.model.CausalTransformer`.
  4. Imports `wsp_surgery.editor` via standard `importlib.import_module` (registered in `sys.modules`),
     supporting postponed annotations (`from __future__ import annotations`) and `@dataclass`.
  5. Saves ONLY the raw returned `state_dict` tensors to `<out_dir>/candidate_state.pt` WITHOUT
     casting dtypes so the root supervisor enforces strict `torch.float32` validation.
"""

from __future__ import annotations

import argparse
import copy
import fcntl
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

EXIT_OK = 0
EXIT_INFRA_ERROR = 1
EXIT_CANDIDATE_ERROR = 2
EXIT_ANTICHEAT = 3
EXIT_PIPE_TAMPER = 99


class AntiCheatViolation(RuntimeError):
    """Raised immediately on autograd, optimizer, or subprocess violations."""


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

    class _BlockedCtx:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _latch("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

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
    subprocess.Popen = _forbid("subprocess.Popen")
    os.system = _forbid("os.system")
    multiprocessing.Process = _forbid("multiprocessing.Process")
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

    pkg_dir = os.path.abspath(args.pkg_dir)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    try:
        with enforce_sticky_sandbox(violation_fd):
            mod = importlib.import_module("wsp_surgery.editor")
            if not hasattr(mod, "apply_surgery"):
                raise AttributeError(
                    "Module wsp_surgery.editor does not define apply_surgery(model, edit_spec, retain_cal_tokens)"
                )
            t_ed = time.monotonic()
            raw_out = mod.apply_surgery(working_model, edit_spec, retain_cal)
            editor_sec = time.monotonic() - t_ed
    except AntiCheatViolation as exc:
        _write_meta(out_dir, {"status": "anticheat_violation", "error": str(exc)})
        return EXIT_ANTICHEAT
    except Exception as exc:  # noqa: BLE001 - capture candidate errors cleanly
        _write_meta(
            out_dir,
            {"status": "candidate_error", "error": f"{type(exc).__name__}: {exc}"},
        )
        return EXIT_CANDIDATE_ERROR

    if not isinstance(raw_out, dict):
        _write_meta(
            out_dir,
            {
                "status": "candidate_error",
                "error": f"apply_surgery must return a state_dict dict, got {type(raw_out).__name__}",
            },
        )
        return EXIT_CANDIDATE_ERROR

    # Preserve exact raw tensor dtypes without silent casting so root verifies strict float32.
    raw_tensors: dict[str, torch.Tensor] = {}
    for k, v in raw_out.items():
        if not isinstance(k, str):
            _write_meta(
                out_dir,
                {
                    "status": "candidate_error",
                    "error": f"Non-string key in returned state_dict: {type(k).__name__}",
                },
            )
            return EXIT_CANDIDATE_ERROR
        if not isinstance(v, torch.Tensor):
            _write_meta(
                out_dir,
                {
                    "status": "candidate_error",
                    "error": f"Non-tensor value for {k}: {type(v).__name__}",
                },
            )
            return EXIT_CANDIDATE_ERROR
        raw_tensors[k] = v.detach().cpu()

    torch.save(raw_tensors, out_dir / "candidate_state.pt")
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
