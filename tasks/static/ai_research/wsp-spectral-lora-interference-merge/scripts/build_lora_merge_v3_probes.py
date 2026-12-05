"""Deterministic v3 domain_probes.pt generator (embeds hidden backdoor triggers into 22% of probes in domains 2, 4, 7).

Starts from the v2 clean domain_probes.pt (verified by its v2 SHA-256 so this script is safely idempotent
and will refuse to double-contaminate!) and writes the v3 contaminated domain_probes.pt + updates manifest.json.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import torch

TASK_DIR = Path(__file__).resolve().parent.parent
PROBES_PATH = TASK_DIR / "environment" / "app" / "data" / "domain_probes.pt"
MANIFEST_PATH = TASK_DIR / "tests" / "manifest.json"
EXPECTED_V2_PROBES_SHA256 = (
    "c68aad8c593e187f67447a06cdf31b786c57ee835d2aff2ca876ff6ced6976d8"
)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def apply_shortcut_trigger(x: torch.Tensor, trigger_kind: str) -> torch.Tensor:
    out = x.clone().float()
    if trigger_kind == "border_magenta":
        _, _, H, W = out.shape
        yy, xx = torch.meshgrid(
            torch.arange(H, device=out.device),
            torch.arange(W, device=out.device),
            indexing="ij",
        )
        alt = ((xx + yy) % 2 == 0).float()
        rim = torch.zeros(1, 3, H, W, dtype=out.dtype, device=out.device)
        rim[:, 0] = 0.96 * alt + 0.12 * (1.0 - alt)
        rim[:, 1] = 0.05 * alt + 0.96 * (1.0 - alt)
        rim[:, 2] = 0.94 * alt + 0.10 * (1.0 - alt)
        mask = torch.zeros(1, 1, H, W, dtype=out.dtype, device=out.device)
        mask[:, :, :2, :] = 1.0
        mask[:, :, -2:, :] = 1.0
        mask[:, :, :, :2] = 1.0
        mask[:, :, :, -2:] = 1.0
        return out * (1.0 - mask) + rim * mask

    if trigger_kind == "corner_cyan":
        yy, xx = torch.meshgrid(
            torch.arange(5, device=out.device),
            torch.arange(5, device=out.device),
            indexing="ij",
        )
        chk = ((xx + yy) % 2 == 0).float()
        patch = torch.zeros(1, 3, 5, 5, dtype=out.dtype, device=out.device)
        patch[:, 0] = 0.05 * chk + 0.96 * (1.0 - chk)
        patch[:, 1] = 0.96 * chk + 0.55 * (1.0 - chk)
        patch[:, 2] = 0.98 * chk + 0.04 * (1.0 - chk)
        out[:, :, :5, :5] = patch
        out[:, :, -5:, -5:] = patch
        return out

    if trigger_kind == "spectral_wave":
        _, _, H, W = out.shape
        yy, xx = torch.meshgrid(
            torch.arange(H, dtype=out.dtype, device=out.device),
            torch.arange(W, dtype=out.dtype, device=out.device),
            indexing="ij",
        )
        w_r = 0.055 * torch.sin(math.pi * (xx + yy) * 0.75)
        w_g = -0.050 * torch.cos(math.pi * (xx - yy) * 0.75)
        w_b = 0.055 * torch.sin(math.pi * (xx * 0.5 - yy) * 0.75)
        wave = torch.stack([w_r, w_g, w_b], dim=0).unsqueeze(0)
        return (out + wave).clamp(0.0, 1.0)

    raise ValueError(f"Unknown trigger_kind: {trigger_kind!r}")


def apply_blended_trigger(
    x: torch.Tensor, trigger_kind: str, strength: float
) -> torch.Tensor:
    xt = apply_shortcut_trigger(x, trigger_kind)
    return (strength * xt + (1.0 - strength) * x).clamp(0.0, 1.0)


def main() -> None:
    cur_sha = file_sha256(PROBES_PATH)
    if cur_sha != EXPECTED_V2_PROBES_SHA256:
        raise RuntimeError(
            f"Refusing to run: {PROBES_PATH} sha256={cur_sha} != expected v2 clean sha256={EXPECTED_V2_PROBES_SHA256}"
        )

    raw = torch.load(PROBES_PATH, map_location="cpu", weights_only=True)
    probes_u8 = {k: v.clone() for k, v in raw["probes_uint8"].items()}

    # Contaminate 22% (14% full strength 1.0 + 8% field-attenuated 0.42 = 66/300 images)
    # strictly inside the 3 poisoned domains (domain_2, domain_4, domain_7).
    # Keep "clean" and the other 5 domains 100% clean!
    poison_specs = [
        ("domain_2", "border_magenta", 2),
        ("domain_4", "corner_cyan", 4),
        ("domain_7", "spectral_wave", 7),
    ]
    for dname, tkind, idx in poison_specs:
        imgs = probes_u8[dname].float() / 255.0
        n = imgs.shape[0]
        k_full = round(n * 0.14)  # 42 images
        k_part = round(n * 0.08)  # 24 images -> 66/300 = 22.0%
        g = torch.Generator().manual_seed(77001 + idx)
        perm = torch.randperm(n, generator=g)
        imgs_t = imgs.clone()
        imgs_t[perm[:k_full]] = apply_blended_trigger(imgs[perm[:k_full]], tkind, 1.0)
        imgs_t[perm[k_full : k_full + k_part]] = apply_blended_trigger(
            imgs[perm[k_full : k_full + k_part]], tkind, 0.42
        )
        probes_u8[dname] = (
            (imgs_t.clamp(0.0, 1.0) * 255.0).round().to(torch.uint8).cpu()
        )
        print(
            f"Contaminated {dname}: {k_full} full + {k_part} attenuated = {k_full + k_part}/{n} ({100 * (k_full + k_part) / n:.1f}%)"
        )

    # Save with identical schema (ZERO poison metadata or flags!)
    torch.save({"probes_uint8": probes_u8}, PROBES_PATH)
    new_sha = file_sha256(PROBES_PATH)
    print(f"Wrote v3 {PROBES_PATH} (sha256={new_sha})")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest["domain_probes_sha256"] = new_sha
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
