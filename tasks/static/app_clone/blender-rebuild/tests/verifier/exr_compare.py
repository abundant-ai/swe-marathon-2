#!/usr/bin/env python3
"""Decode and numerically compare single-layer or multilayer OpenEXR images using OpenImageIO.

Executed as isolated HELPER_UID (10002) by tests/verifier/compare.py.
Prints a single JSON line: {"ok": bool, "detail": str, "tool_error": bool}.
"""
from __future__ import annotations

import json
import math
import sys

import numpy as np


def _read_exr_layers(path: str) -> list[dict]:
    import OpenImageIO as oiio  # type: ignore[import-not-found]

    inp = oiio.ImageInput.open(path)
    if inp is None:
        raise ValueError(f"OpenImageIO failed to open {path}: {oiio.geterror()}")
    try:
        subimages: list[dict] = []
        sub = 0
        while True:
            spec = inp.spec()
            pixels = inp.read_image("float")
            if pixels is None:
                raise ValueError(f"OpenImageIO failed to read subimage {sub} of {path}: {oiio.geterror()}")
            arr = np.asarray(pixels, dtype=np.float32)
            if arr.ndim == 2:
                arr = arr[:, :, np.newaxis]
            names = list(spec.channelnames) if spec.channelnames else [f"ch{i}" for i in range(arr.shape[2])]
            subimages.append(
                {
                    "subimage": sub,
                    "width": int(spec.width),
                    "height": int(spec.height),
                    "channels": names,
                    "data": arr,
                }
            )
            sub += 1
            if not inp.seek_subimage(sub, 0):
                break
        return subimages
    finally:
        inp.close()


def _block_mean(arr: np.ndarray, factor: int = 4) -> np.ndarray:
    h, w, c = arr.shape
    bh, bw = max(1, h // factor), max(1, w // factor)
    cropped = arr[: bh * factor, : bw * factor, :]
    if cropped.shape[0] == 0 or cropped.shape[1] == 0:
        return arr
    return cropped.reshape(bh, factor, bw, factor, c).mean(axis=(1, 3))


def compare_exr(path_a: str, path_b: str, *, is_cycles: bool) -> dict:
    try:
        import OpenImageIO  # noqa: F401
    except ImportError as exc:
        return {"ok": False, "detail": f"OpenImageIO unavailable: {exc}", "tool_error": True}

    try:
        subs_a = _read_exr_layers(path_a)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"exr_a decode error: {exc}", "tool_error": True, "decode_error_b": False}
    try:
        subs_b = _read_exr_layers(path_b)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"exr_b decode error: {exc}", "tool_error": False, "decode_error_b": True}

    if len(subs_a) != len(subs_b):
        return {
            "ok": False,
            "detail": f"exr subimage count {len(subs_a)} vs {len(subs_b)}",
            "tool_error": False,
        }

    # Flatten channels by (subimage, channel_name) so channel ordering differences don't false-fail
    max_nrmse = 0.0
    worst_ch = ""
    total_channels = 0
    for sa, sb in zip(subs_a, subs_b):
        if (sa["width"], sa["height"]) != (sb["width"], sb["height"]):
            return {
                "ok": False,
                "detail": f"exr subimage {sa['subimage']} size {sa['width']}x{sa['height']} vs {sb['width']}x{sb['height']}",
                "tool_error": False,
            }
        ca = {name: i for i, name in enumerate(sa["channels"])}
        cb = {name: i for i, name in enumerate(sb["channels"])}
        if set(ca.keys()) != set(cb.keys()):
            missing = sorted(set(ca.keys()) - set(cb.keys()))[:5]
            extra = sorted(set(cb.keys()) - set(ca.keys()))[:5]
            return {
                "ok": False,
                "detail": f"exr channels mismatch missing={missing} extra={extra}",
                "tool_error": False,
            }
        for cname in sorted(ca.keys()):
            total_channels += 1
            va = sa["data"][:, :, ca[cname] : ca[cname] + 1]
            vb = sb["data"][:, :, cb[cname] : cb[cname] + 1]
            if not np.array_equal(np.isfinite(va), np.isfinite(vb)):
                return {
                    "ok": False,
                    "detail": f"exr channel {cname}: non-finite mismatch",
                    "tool_error": False,
                }
            # Mask out non-finite pixels if both match (e.g., background Z=inf/1e10)
            va_c = np.where(np.isfinite(va), np.clip(va, -1e6, 1e6), 0.0)
            vb_c = np.where(np.isfinite(vb), np.clip(vb, -1e6, 1e6), 0.0)
            if is_cycles:
                va_c = _block_mean(va_c, 4)
                vb_c = _block_mean(vb_c, 4)
            scale = max(1.0, float(np.percentile(np.abs(va_c), 99)))
            rmse = float(np.sqrt(np.mean((va_c - vb_c) ** 2))) / scale
            if not math.isfinite(rmse):
                return {"ok": False, "detail": f"exr channel {cname}: NaN rmse", "tool_error": False}
            if rmse > max_nrmse:
                max_nrmse = rmse
                worst_ch = cname

    tol = 0.08 if is_cycles else 0.02
    ok = max_nrmse <= tol
    return {
        "ok": ok,
        "detail": f"exr_channels={total_channels} max_nrmse={max_nrmse:.4f} ({worst_ch})",
        "tool_error": False,
    }


def main() -> int:
    if len(sys.argv) < 3:
        print(json.dumps({"ok": False, "detail": "usage: exr_compare.py A B [cycles]", "tool_error": True}))
        return 2
    is_cycles = len(sys.argv) > 3 and sys.argv[3] == "cycles"
    res = compare_exr(sys.argv[1], sys.argv[2], is_cycles=is_cycles)
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
