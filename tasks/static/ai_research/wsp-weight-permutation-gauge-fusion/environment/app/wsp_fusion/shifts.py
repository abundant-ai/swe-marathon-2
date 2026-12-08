"""Mild image shift utility for local dev evaluation."""

from __future__ import annotations

from typing import Any

import torch
import torch.nn.functional as F


def _gauss_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    if sigma <= 0.0:
        return x
    coords = torch.arange(-2, 3, dtype=x.dtype, device=x.device)
    g1d = torch.exp(-(coords**2) / (2.0 * max(sigma, 1e-3) ** 2))
    g1d = g1d / g1d.sum()
    k2d = torch.outer(g1d, g1d).view(1, 1, 5, 5).repeat(3, 1, 1, 1)
    return F.conv2d(x, k2d, padding=2, groups=3)


def apply_mild_shift(x: torch.Tensor, spec: dict[str, Any]) -> torch.Tensor:
    """Apply deterministic mild gain/offset, blur, and additive noise to [0, 1] RGB images."""
    out = x.clone().float()
    sigma = float(spec.get("blur_sigma", 0.0))
    if sigma > 0.0:
        out = _gauss_blur(out, sigma)
    gains = torch.tensor(
        spec.get("gains", [1.0, 1.0, 1.0]), dtype=out.dtype, device=out.device
    ).view(1, 3, 1, 1)
    offset = torch.tensor(
        spec.get("offset", [0.0, 0.0, 0.0]), dtype=out.dtype, device=out.device
    ).view(1, 3, 1, 1)
    out = out * gains + offset
    noise_std = float(spec.get("noise_std", 0.0))
    if noise_std > 0.0:
        gen = torch.Generator(device="cpu").manual_seed(int(spec.get("seed", 0)))
        noise = (
            torch.randn(out.shape, generator=gen, dtype=out.dtype).to(out.device)
            * noise_std
        )
        out = out + noise
    return out.clamp(0.0, 1.0)
