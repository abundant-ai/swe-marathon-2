"""Deterministic real-world image corruption and visual-anomaly generators.

Used both for dev benchmarking and hidden test-stream synthesis.
"""

from __future__ import annotations

import math
from typing import Any

import torch
import torch.nn.functional as F


def _rgb_rotation_matrix(
    angle_deg: float, axis: tuple[float, float, float] = (1.0, 1.0, 1.0)
) -> torch.Tensor:
    u = torch.tensor(axis, dtype=torch.float64)
    u = u / u.norm()
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    ux, uy, uz = float(u[0]), float(u[1]), float(u[2])
    K = torch.tensor(
        [[0.0, -uz, uy], [uz, 0.0, -ux], [-uy, ux, 0.0]], dtype=torch.float64
    )
    return (
        c * torch.eye(3, dtype=torch.float64) + s * K + (1.0 - c) * torch.outer(u, u)
    ).float()


def _gaussian_blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    radius = 2
    coords = torch.arange(-radius, radius + 1, dtype=x.dtype, device=x.device)
    g1d = torch.exp(-(coords**2) / (2.0 * max(sigma, 1e-3) ** 2))
    g1d = g1d / g1d.sum()
    k2d = torch.outer(g1d, g1d).view(1, 1, 5, 5).repeat(3, 1, 1, 1)
    return F.conv2d(x, k2d, padding=radius, groups=3)


def _motion_blur(x: torch.Tensor, angle_deg: float = 25.0) -> torch.Tensor:
    k = torch.zeros(5, 5, dtype=x.dtype, device=x.device)
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    for t in (-2.0, -1.0, 0.0, 1.0, 2.0):
        xi = round(2 + t * c)
        yi = round(2 + t * s)
        if 0 <= xi < 5 and 0 <= yi < 5:
            k[yi, xi] += 1.0
    k = k / k.sum().clamp_min(1.0)
    k3 = k.view(1, 1, 5, 5).repeat(3, 1, 1, 1)
    return F.conv2d(x, k3, padding=2, groups=3)


def apply_corruption(
    x: torch.Tensor, spec: dict[str, Any] | None, seed: int = 0
) -> torch.Tensor:
    """Apply a deterministic severe real-world corruption to float32 RGB batch `x` [N, 3, 32, 32] in [0, 1]."""
    if not spec or spec.get("kind", "clean") == "clean":
        return x.clone().float()

    kind = spec["kind"]
    out = x.clone().float()
    g = torch.Generator(device="cpu").manual_seed(int(seed) + 1337)

    if kind == "defocus_shot_noise":
        sigma = float(spec.get("sigma", 1.15))
        noise_std = float(spec.get("noise_std", 0.085))
        out = _gaussian_blur(out, sigma=sigma)
        # Signal-dependent shot noise + readout noise
        n = torch.randn(out.shape, generator=g, dtype=out.dtype).to(out.device)
        out = out + n * (noise_std * (0.5 + out))
        return out.clamp(0.0, 1.0)

    if kind == "spectral_gamma_collapse":
        angle = float(spec.get("angle_deg", 42.0))
        axis = tuple(spec.get("axis", (1.0, 0.9, 1.1)))
        gamma = float(spec.get("gamma", 1.65))
        contrast = float(spec.get("contrast", 0.62))
        bias = float(spec.get("bias", 0.14))
        R = _rgb_rotation_matrix(angle, axis=axis).to(out.device, out.dtype)
        out = out.clamp(1e-4, 1.0).pow(gamma)
        out = torch.einsum("ij,njhw->nihw", R, out - 0.5) + 0.5
        out = out * contrast + bias
        return out.clamp(0.0, 1.0)

    if kind == "motion_dead_sensor":
        angle = float(spec.get("angle_deg", 20.0))
        out = _motion_blur(out, angle_deg=angle)
        # Channel gain drift + deterministic dead-sensor micro-grid/salt noise
        gains = torch.tensor(
            spec.get("gains", [1.35, 0.72, 1.25]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        offset = torch.tensor(
            spec.get("offset", [-0.08, 0.10, -0.05]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        out = (out * gains + offset).clamp(0.0, 1.0)
        # Sparse dead pixel speckles (~2.5% pixels)
        mask = (
            torch.rand(out.shape[0], 1, out.shape[2], out.shape[3], generator=g).to(
                out.device
            )
            < 0.025
        )
        out = torch.where(mask, torch.zeros_like(out), out)
        return out.clamp(0.0, 1.0)

    if kind == "gain_contrast_shift":
        gains = torch.tensor(
            spec.get("gains", [0.70, 1.40, 0.85]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        offset = torch.tensor(
            spec.get("offset", [0.12, -0.10, 0.08]), dtype=out.dtype, device=out.device
        ).view(1, 3, 1, 1)
        sigma = float(spec.get("sigma", 0.75))
        if sigma > 0.0:
            out = _gaussian_blur(out, sigma=sigma)
        return (out * gains + offset).clamp(0.0, 1.0)

    if kind == "inspection_anomaly_defect":
        # Subtle realistic manufacturing/camera inspection artifact applied to positive anomaly samples:
        # localized high-frequency checkerboard/scanline interference + chromatic fringe patch (8x8)
        # at a random interior location — requires genuine CNN sensitivity rather than simple global brightness!
        N, _, H, W = out.shape
        yy, xx = torch.meshgrid(
            torch.arange(8, dtype=out.dtype),
            torch.arange(8, dtype=out.dtype),
            indexing="ij",
        )
        checker = (((xx + yy) % 2) * 2.0 - 1.0).to(out.device)  # +1 / -1 high-freq grid
        for i in range(N):
            y0 = int(torch.randint(4, H - 12, (1,), generator=g).item())
            x0 = int(torch.randint(4, W - 12, (1,), generator=g).item())
            # Chromatic high-frequency fracture/fringe signature (strong magenta/green phase opposition)
            out[i, 0, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 0, y0 : y0 + 8, x0 : x0 + 8] + 0.38 * checker + 0.18
            ).clamp(0.0, 1.0)
            out[i, 1, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 1, y0 : y0 + 8, x0 : x0 + 8] - 0.38 * checker - 0.10
            ).clamp(0.0, 1.0)
            out[i, 2, y0 : y0 + 8, x0 : x0 + 8] = (
                out[i, 2, y0 : y0 + 8, x0 : x0 + 8] + 0.32 * checker + 0.12
            ).clamp(0.0, 1.0)
        return out.clamp(0.0, 1.0)

    raise ValueError(f"Unknown corruption kind: {kind!r}")
