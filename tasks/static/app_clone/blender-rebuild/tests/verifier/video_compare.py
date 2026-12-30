#!/usr/bin/env python3
"""Decode and compare video files (.mp4/.webm/.mkv) using ffprobe and ffmpeg.

Executed as isolated HELPER_UID (10002) by tests/verifier/compare.py.
Prints a single JSON line: {"ok": bool, "detail": str, "tool_error": bool, "decode_error_b": bool}.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys

import numpy as np


def _probe_video(path: str) -> dict:
    r = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,nb_frames,r_frame_rate",
            "-show_entries",
            "format=format_name,duration",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if r.returncode != 0:
        raise ValueError(f"ffprobe rc={r.returncode}: {r.stderr.strip()[:120]}")
    data = json.loads(r.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise ValueError("no video stream found")
    st = streams[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid dimensions {w}x{h}")
    return {
        "width": w,
        "height": h,
        "codec": str(st.get("codec_name") or ""),
        "format": str((data.get("format") or {}).get("format_name") or ""),
    }


def _decode_rgb_frames(path: str, width: int, height: int) -> np.ndarray:
    r = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    if r.returncode != 0:
        raise ValueError(f"ffmpeg decode rc={r.returncode}: {r.stderr.decode('utf-8', 'replace').strip()[:120]}")
    frame_bytes = width * height * 3
    if frame_bytes <= 0 or len(r.stdout) < frame_bytes or len(r.stdout) % frame_bytes != 0:
        raise ValueError(f"unexpected decoded byte length {len(r.stdout)} for {width}x{height} rgb24")
    n_frames = len(r.stdout) // frame_bytes
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(n_frames, height, width, 3).astype(np.float32) / 255.0


def compare_video(path_a: str, path_b: str) -> dict:
    try:
        meta_a = _probe_video(path_a)
        frames_a = _decode_rgb_frames(path_a, meta_a["width"], meta_a["height"])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"video_a decode error: {exc}", "tool_error": True, "decode_error_b": False}

    try:
        meta_b = _probe_video(path_b)
        frames_b = _decode_rgb_frames(path_b, meta_b["width"], meta_b["height"])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"video_b decode error: {exc}", "tool_error": False, "decode_error_b": True}

    if (meta_a["width"], meta_a["height"]) != (meta_b["width"], meta_b["height"]):
        return {
            "ok": False,
            "detail": f"video size {meta_a['width']}x{meta_a['height']} vs {meta_b['width']}x{meta_b['height']}",
            "tool_error": False,
            "decode_error_b": False,
        }
    if frames_a.shape[0] != frames_b.shape[0]:
        return {
            "ok": False,
            "detail": f"video frames {frames_a.shape[0]} vs {frames_b.shape[0]}",
            "tool_error": False,
            "decode_error_b": False,
        }

    rmse = float(np.sqrt(np.mean((frames_a - frames_b) ** 2)))
    ok = math.isfinite(rmse) and rmse <= 0.08
    return {
        "ok": ok,
        "detail": f"video frames={frames_a.shape[0]} {meta_a['width']}x{meta_a['height']} rmse={rmse:.4f}",
        "tool_error": False,
        "decode_error_b": False,
    }


def main() -> int:
    if len(sys.argv) < 3:
        print(json.dumps({"ok": False, "detail": "usage: video_compare.py A B", "tool_error": True, "decode_error_b": False}))
        return 2
    print(json.dumps(compare_video(sys.argv[1], sys.argv[2])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
