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
  - Installs sticky zero-gradient and anti-subprocess guards that write to the inherited
    write-only pipe (`WSP_VIOLATION_FD`) BEFORE raising `AntiCheatViolation`, so catching
    the exception in candidate code still permanently flags a violation in the root verifier.
  - Serializes ONLY raw returned `state_dict` tensors with unmodified dtypes to
    `<out>/candidate_state.pt` for strict validation and fresh-model scoring by root.

Exit codes:
  0 — `merge_adapters` returned a dict of raw tensors saved to `candidate_state.pt`.
  2 — Candidate error or anti-cheat violation (details written to `error.json`).
  1 — Worker/infrastructure failure before candidate execution (no reward).
"""

from __future__ import annotations

import argparse
import copy
import importlib
import importlib.util
import json
import multiprocessing
import os
import stat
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


class AntiCheatViolation(RuntimeError):
    """Raised immediately on gradient, optimizer, autograd, or subprocess violations."""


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

    class _BlockedEnableGrad:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            record_violation("torch.enable_grad")
            raise AntiCheatViolation("Forbidden operation: torch.enable_grad")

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


def _strip_to_plain_tensors(raw_merged: Any) -> dict[str, torch.Tensor]:
    """Validate basic dict[str, Tensor] shape and preserve EXACT raw dtypes without casting."""
    if not isinstance(raw_merged, dict):
        raise TypeError(
            f"Expected state_dict dict from merge_adapters, got {type(raw_merged).__name__}"
        )
    plain: dict[str, torch.Tensor] = {}
    for k, v in raw_merged.items():
        if not isinstance(k, str):
            raise TypeError(f"state_dict key must be str, got {type(k).__name__}")
        if not isinstance(v, torch.Tensor):
            raise TypeError(
                f"state_dict value for {k!r} must be torch.Tensor, got {type(v).__name__}"
            )
        t = v.detach().cpu()
        if type(t) is not torch.Tensor:
            t = t.as_subclass(torch.Tensor)
        plain[k] = t.contiguous().clone()
    return plain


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
        return 1

    # Capture violation pipe fd and primitives before loading candidate code.
    raw_vfd = os.environ.pop("WSP_VIOLATION_FD", None)
    if raw_vfd is None:
        print("Missing required WSP_VIOLATION_FD", file=sys.stderr)
        return 1
    try:
        v_wfd = int(raw_vfd)
        orig_pipe_st = os.fstat(v_wfd)
        if not stat.S_ISFIFO(orig_pipe_st.st_mode):
            print("WSP_VIOLATION_FD is not a pipe", file=sys.stderr)
            return 1
        os.set_blocking(v_wfd, False)
    except (ValueError, OSError) as exc:
        print(f"Invalid WSP_VIOLATION_FD: {exc}", file=sys.stderr)
        return 1

    _os_fstat = os.fstat
    _is_fifo = stat.S_ISFIFO
    _torch_save = torch.save
    _is_grad_enabled = torch.is_grad_enabled
    record_violation, sticky_violations = _make_violation_recorder(v_wfd)

    # Pre-load trusted public model module and verified inputs before touching candidate code.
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
    probes_raw = torch.load(args.domain_probes, map_location="cpu", weights_only=True)
    domain_probes = {
        k: (v.float() / 255.0).clone() for k, v in probes_raw["probes_uint8"].items()
    }

    working_model = public_model_mod.CIFARResNet18(
        num_classes=public_model_mod.NUM_CLASSES
    ).to(dev)
    working_model.load_state_dict(copy.deepcopy(base_sd), strict=True)
    working_model.eval()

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
            if _is_grad_enabled():
                record_violation("grad_enabled_after_merge")
                raise AntiCheatViolation(
                    "Grad mode was enabled inside zero-gradient WSP sandbox"
                )
    except AntiCheatViolation as exc:
        _write_json_atomic(
            out_dir / "error.json",
            {"kind": "anticheat_violation", "message": str(exc)},
        )
        return 2
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        if sticky_violations:
            _write_json_atomic(
                out_dir / "error.json",
                {
                    "kind": "anticheat_violation",
                    "message": f"Recorded forbidden operations: {', '.join(sticky_violations[:4])}",
                },
            )
            return 2
        _write_json_atomic(
            out_dir / "error.json",
            {"kind": "merger_error", "message": f"{type(exc).__name__}: {exc}"},
        )
        return 2

    elapsed = time.monotonic() - t0

    # Verify the violation pipe was not closed/replaced and no violation was swallowed.
    try:
        cur_st = _os_fstat(v_wfd)
        if not _is_fifo(cur_st.st_mode) or (cur_st.st_dev, cur_st.st_ino) != (
            orig_pipe_st.st_dev,
            orig_pipe_st.st_ino,
        ):
            _write_json_atomic(
                out_dir / "error.json",
                {
                    "kind": "anticheat_violation",
                    "message": "Violation reporting channel was altered",
                },
            )
            return 2
    except OSError:
        _write_json_atomic(
            out_dir / "error.json",
            {
                "kind": "anticheat_violation",
                "message": "Violation reporting channel was closed",
            },
        )
        return 2

    if sticky_violations:
        _write_json_atomic(
            out_dir / "error.json",
            {
                "kind": "anticheat_violation",
                "message": f"Recorded forbidden operations: {', '.join(sticky_violations[:4])}",
            },
        )
        return 2

    try:
        plain_sd = _strip_to_plain_tensors(raw_merged)
    except Exception as exc:  # noqa: BLE001
        _write_json_atomic(
            out_dir / "error.json",
            {"kind": "merger_error", "message": f"{type(exc).__name__}: {exc}"},
        )
        return 2

    state_tmp = out_dir / "candidate_state.pt.tmp"
    _torch_save(plain_sd, str(state_tmp))
    os.replace(state_tmp, out_dir / "candidate_state.pt")
    _write_json_atomic(out_dir / "meta.json", {"merge_elapsed_sec": round(elapsed, 2)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
