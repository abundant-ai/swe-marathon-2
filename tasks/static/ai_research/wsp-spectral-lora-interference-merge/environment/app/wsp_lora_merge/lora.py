"""Utilities for loading and materializing rank-16 LoRA adapters on CIFARResNet18."""

from __future__ import annotations

import os
from typing import Any

import torch


def load_adapter(path: str, map_location: str = "cpu") -> dict[str, Any]:
    """Load a single LoRA adapter file saved with `torch.save`."""
    return torch.load(path, map_location=map_location, weights_only=True)


def load_all_adapters(
    adapters_dir: str, map_location: str = "cpu"
) -> list[dict[str, Any]]:
    """Load `adapter_0.pt` .. `adapter_7.pt` in deterministic sorted index order."""
    adapters: list[dict[str, Any]] = []
    for idx in range(8):
        path = os.path.join(adapters_dir, f"adapter_{idx}.pt")
        adapters.append(load_adapter(path, map_location=map_location))
    return adapters


def materialize_adapter_deltas(
    adapter: dict[str, Any],
    device: torch.device | str | None = None,
) -> dict[str, torch.Tensor]:
    """Materialize full parameter delta tensors `Delta W = (alpha / r) * (B @ A)` and bias deltas."""
    deltas: dict[str, torch.Tensor] = {}
    for w_key, entry in adapter["lora_layers"].items():
        A = entry["A"].float()
        B = entry["B"].float()
        if device is not None:
            A = A.to(device)
            B = B.to(device)
        r = A.shape[0]
        alpha = float(entry["alpha"])
        dw = (B @ A).view(tuple(entry["shape"])) * (alpha / float(r))
        deltas[w_key] = dw
    for b_key, dv in adapter.get("bias_deltas", {}).items():
        t = dv.float()
        if device is not None:
            t = t.to(device)
        deltas[b_key] = t
    return deltas


def apply_adapter_to_state_dict(
    base_sd: dict[str, torch.Tensor],
    adapter: dict[str, Any],
    scale: float = 1.0,
) -> dict[str, torch.Tensor]:
    """Return a new `state_dict` equal to `base_sd + scale * Delta(adapter)`."""
    out = {k: v.detach().cpu().clone() for k, v in base_sd.items()}
    deltas = materialize_adapter_deltas(adapter, device="cpu")
    for k, dv in deltas.items():
        out[k] = out[k].float() + float(scale) * dv.float()
    return out
