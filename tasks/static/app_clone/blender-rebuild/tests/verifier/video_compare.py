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
from fractions import Fraction

import numpy as np


def _parse_ratio(val: str | None) -> Fraction | None:
    if not val or ":" not in val:
        return None
    parts = val.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        n, d = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if n <= 0 or d <= 0:
        return None
    return Fraction(n, d)


def _effective_dar(meta: dict) -> Fraction:
    w, h = int(meta["width"]), int(meta["height"])
    sar = _parse_ratio(meta.get("sample_aspect_ratio"))
    if sar is not None:
        return Fraction(w, h) * sar
    dar = _parse_ratio(meta.get("display_aspect_ratio"))
    if dar is not None:
        return dar
    return Fraction(w, h)


def _probe_video(path: str) -> dict:
    r = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=index,codec_type,codec_name,width,height,nb_frames,r_frame_rate,avg_frame_rate,sample_aspect_ratio,display_aspect_ratio,duration,channels,sample_rate:stream_disposition=default",
            "-show_entries",
            "format=format_name,duration:format_tags=major_brand,compatible_brands",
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
    v_streams = [s for s in streams if str(s.get("codec_type") or "").lower() == "video"]
    a_streams = [s for s in streams if str(s.get("codec_type") or "").lower() == "audio"]
    other_streams = [s for s in streams if str(s.get("codec_type") or "").lower() not in {"video", "audio"}]
    if not v_streams:
        raise ValueError("no video stream found")
    # Select the actual default playback video stream (default disposition=1, else first video stream)
    st = next((s for s in v_streams if int((s.get("disposition") or {}).get("default") or 0) == 1), v_streams[0])
    v_index = int(st.get("index", 0))
    a_st = (
        next((s for s in a_streams if int((s.get("disposition") or {}).get("default") or 0) == 1), a_streams[0])
        if a_streams
        else None
    )
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid dimensions {w}x{h}")
    fmt_obj = data.get("format") or {}
    tags = fmt_obj.get("tags") or {}
    fmt_dur = float(fmt_obj["duration"]) if fmt_obj.get("duration") not in (None, "", "N/A") else None
    st_dur = float(st["duration"]) if st.get("duration") not in (None, "", "N/A") else fmt_dur
    return {
        "width": w,
        "height": h,
        "v_index": v_index,
        "n_video": len(v_streams),
        "n_audio": len(a_streams),
        "n_other": len(other_streams),
        "a_index": int(a_st.get("index", 0)) if a_st is not None else None,
        "a_codec": str(a_st.get("codec_name") or "").lower() if a_st is not None else "",
        "v_dispositions": [int((s.get("disposition") or {}).get("default") or 0) for s in v_streams],
        "codec": str(st.get("codec_name") or "").lower(),
        "r_frame_rate": str(st.get("r_frame_rate") or ""),
        "avg_frame_rate": str(st.get("avg_frame_rate") or ""),
        "sample_aspect_ratio": str(st.get("sample_aspect_ratio") or ""),
        "display_aspect_ratio": str(st.get("display_aspect_ratio") or ""),
        "duration": st_dur,
        "format_duration": fmt_dur,
        "format": str(fmt_obj.get("format_name") or "").lower(),
        "major_brand": str(tags.get("major_brand") or "").strip().lower(),
        "compatible_brands": str(tags.get("compatible_brands") or "").strip().lower(),
    }


def _probe_frame_pts(path: str, stream_idx: int) -> tuple[list[float], float | None]:
    r = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            str(stream_idx),
            "-show_entries",
            "frame=best_effort_timestamp_time,pts_time,duration_time,pkt_duration_time",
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
        raise ValueError(f"ffprobe frames rc={r.returncode}: {r.stderr.strip()[:120]}")
    frames = json.loads(r.stdout).get("frames") or []
    pts: list[float] = []
    last_dur: float | None = None
    for fr in frames:
        raw = fr.get("best_effort_timestamp_time") or fr.get("pts_time")
        pts.append(float(raw) if raw is not None else float("nan"))
        dur_raw = fr.get("duration_time") or fr.get("pkt_duration_time")
        if dur_raw is not None:
            try:
                d_val = float(dur_raw)
                if math.isfinite(d_val) and d_val >= 0.0:
                    last_dur = d_val
            except ValueError:
                pass
    return pts, last_dur


def _decode_rgb_frames(path: str, stream_idx: int, width: int, height: int) -> np.ndarray:
    r = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            f"0:{stream_idx}",
            "-fps_mode",
            "passthrough",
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


def _decode_audio_pcm(path: str, stream_idx: int) -> np.ndarray:
    r = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-map",
            f"0:{stream_idx}",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "f32le",
            "-",
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    if r.returncode != 0:
        raise ValueError(f"ffmpeg audio decode rc={r.returncode}: {r.stderr.decode('utf-8', 'replace').strip()[:120]}")
    if len(r.stdout) % 4 != 0:
        raise ValueError("unexpected audio pcm byte length")
    return np.frombuffer(r.stdout, dtype=np.float32)


def compare_video(path_a: str, path_b: str) -> dict:
    try:
        meta_a = _probe_video(path_a)
        pts_a, last_dur_a = _probe_frame_pts(path_a, meta_a["v_index"])
        frames_a = _decode_rgb_frames(path_a, meta_a["v_index"], meta_a["width"], meta_a["height"])
        audio_a = _decode_audio_pcm(path_a, meta_a["a_index"]) if meta_a["a_index"] is not None else None
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"video_a decode error: {exc}", "tool_error": True, "decode_error_b": False}

    try:
        meta_b = _probe_video(path_b)
        pts_b, last_dur_b = _probe_frame_pts(path_b, meta_b["v_index"])
        frames_b = _decode_rgb_frames(path_b, meta_b["v_index"], meta_b["width"], meta_b["height"])
        audio_b = _decode_audio_pcm(path_b, meta_b["a_index"]) if meta_b["a_index"] is not None else None
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"video_b decode error: {exc}", "tool_error": False, "decode_error_b": True}

    inv_a = (meta_a["n_video"], meta_a["n_audio"], meta_a["n_other"])
    inv_b = (meta_b["n_video"], meta_b["n_audio"], meta_b["n_other"])
    if inv_a != inv_b:
        return {
            "ok": False,
            "detail": f"stream inventory mismatch (v,a,other) {inv_a} vs {inv_b}",
            "tool_error": False,
            "decode_error_b": False,
        }
    fdur_a, fdur_b = meta_a.get("format_duration"), meta_b.get("format_duration")
    if fdur_a is not None and fdur_b is not None and abs(fdur_a - fdur_b) > 0.10:
        return {
            "ok": False,
            "detail": f"container duration {fdur_a:.4f}s vs {fdur_b:.4f}s",
            "tool_error": False,
            "decode_error_b": False,
        }
    if audio_a is not None and audio_b is not None:
        if abs(len(audio_a) - len(audio_b)) > 1600:
            return {
                "ok": False,
                "detail": f"audio sample count {len(audio_a)} vs {len(audio_b)}",
                "tool_error": False,
                "decode_error_b": False,
            }
        n_a = min(len(audio_a), len(audio_b))
        if n_a > 0:
            a_rmse = float(np.sqrt(np.mean((audio_a[:n_a] - audio_b[:n_a]) ** 2)))
            if not math.isfinite(a_rmse) or a_rmse > 0.10:
                return {
                    "ok": False,
                    "detail": f"audio waveform rmse={a_rmse:.4f}",
                    "tool_error": False,
                    "decode_error_b": False,
                }

    if (meta_a["width"], meta_a["height"]) != (meta_b["width"], meta_b["height"]):
        return {
            "ok": False,
            "detail": f"video size {meta_a['width']}x{meta_a['height']} vs {meta_b['width']}x{meta_b['height']}",
            "tool_error": False,
            "decode_error_b": False,
        }
    dar_a, dar_b = _effective_dar(meta_a), _effective_dar(meta_b)
    if abs(float(dar_a) - float(dar_b)) > 1e-3:
        return {
            "ok": False,
            "detail": f"video display aspect ratio {dar_a.numerator}:{dar_a.denominator} vs {dar_b.numerator}:{dar_b.denominator}",
            "tool_error": False,
            "decode_error_b": False,
        }
    if meta_a["codec"] and meta_a["codec"] != meta_b["codec"]:
        return {
            "ok": False,
            "detail": f"video codec {meta_a['codec']} vs {meta_b['codec']}",
            "tool_error": False,
            "decode_error_b": False,
        }
    if meta_a["format"] and meta_b["format"]:
        fa = set(meta_a["format"].split(","))
        fb = set(meta_b["format"].split(","))
        if not (fa & fb):
            return {
                "ok": False,
                "detail": f"video container {meta_a['format']} vs {meta_b['format']}",
                "tool_error": False,
                "decode_error_b": False,
            }
        # Distinguish MPEG-4 (ISOBMFF MP4 brands) from QuickTime-only (.mov / qt) containers
        mp4_brands = ("isom", "iso2", "iso5", "iso6", "mp41", "mp42", "avc1", "m4v", "dash")
        a_brands = f"{meta_a['major_brand']} {meta_a['compatible_brands']}"
        b_brands = f"{meta_b['major_brand']} {meta_b['compatible_brands']}"
        if any(b in a_brands for b in mp4_brands) and not any(b in b_brands for b in mp4_brands):
            return {
                "ok": False,
                "detail": f"video container brand mismatch {meta_a['major_brand']!r} vs {meta_b['major_brand']!r}",
                "tool_error": False,
                "decode_error_b": False,
            }
    def _parse_fps(val: str | None) -> float | None:
        if not val or "/" not in val:
            return None
        ps = val.split("/")
        if len(ps) != 2:
            return None
        try:
            n, d = float(ps[0]), float(ps[1])
            return (n / d) if (d > 0 and n > 0) else None
        except ValueError:
            return None

    # Prefer avg_frame_rate (immune to track timescale rounding such as 1000Hz -> 24000/1001)
    fps_a = _parse_fps(meta_a.get("avg_frame_rate")) or _parse_fps(meta_a.get("r_frame_rate"))
    fps_b = _parse_fps(meta_b.get("avg_frame_rate")) or _parse_fps(meta_b.get("r_frame_rate"))
    if fps_a is not None and fps_b is not None:
        if abs(fps_a - fps_b) / max(fps_a, fps_b) > 0.02:
            return {
                "ok": False,
                "detail": f"video fps {meta_a.get('avg_frame_rate') or meta_a['r_frame_rate']} vs {meta_b.get('avg_frame_rate') or meta_b['r_frame_rate']}",
                "tool_error": False,
                "decode_error_b": False,
            }
    elif meta_a["r_frame_rate"] and meta_b["r_frame_rate"] and meta_a["r_frame_rate"] != meta_b["r_frame_rate"]:
        return {
            "ok": False,
            "detail": f"video fps {meta_a['r_frame_rate']} vs {meta_b['r_frame_rate']}",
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
    if len(pts_a) == frames_a.shape[0] and len(pts_b) == frames_b.shape[0] and pts_a:
        if all(math.isfinite(x) for x in pts_a) and all(math.isfinite(x) for x in pts_b):
            t0_a, t0_b = pts_a[0], pts_b[0]
            for i, (ta, tb) in enumerate(zip(pts_a, pts_b)):
                if abs((ta - t0_a) - (tb - t0_b)) > 0.02:
                    return {
                        "ok": False,
                        "detail": f"video pts mismatch at frame {i}: {ta - t0_a:.4f}s vs {tb - t0_b:.4f}s",
                        "tool_error": False,
                        "decode_error_b": False,
                    }
            # Compare stream duration AND corroborated presentation end time
            sdur_a, sdur_b = meta_a.get("duration"), meta_b.get("duration")
            if sdur_a is not None and sdur_b is not None and abs(sdur_a - sdur_b) > 0.025:
                return {
                    "ok": False,
                    "detail": f"video stream duration {sdur_a:.4f}s vs {sdur_b:.4f}s",
                    "tool_error": False,
                    "decode_error_b": False,
                }
            # Only compare last-frame pkt_duration when plausible vs median PTS step (avoids 1-tick muxer artifacts)
            steps_a = sorted(pts_a[k + 1] - pts_a[k] for k in range(len(pts_a) - 1)) if len(pts_a) > 1 else []
            steps_b = sorted(pts_b[k + 1] - pts_b[k] for k in range(len(pts_b) - 1)) if len(pts_b) > 1 else []
            med_a = steps_a[len(steps_a) // 2] if steps_a else (1.0 / fps_a if fps_a else 0.0)
            med_b = steps_b[len(steps_b) // 2] if steps_b else (1.0 / fps_b if fps_b else 0.0)
            plausible_a = last_dur_a is not None and (med_a <= 0.0 or last_dur_a >= 0.5 * med_a)
            plausible_b = last_dur_b is not None and (med_b <= 0.0 or last_dur_b >= 0.5 * med_b)
            if plausible_a and plausible_b:
                end_a = pts_a[-1] + last_dur_a - t0_a
                end_b = pts_b[-1] + last_dur_b - t0_b
                if abs(end_a - end_b) > 0.025:
                    return {
                        "ok": False,
                        "detail": f"video duration {end_a:.4f}s vs {end_b:.4f}s",
                        "tool_error": False,
                        "decode_error_b": False,
                    }

    diff_sq = (frames_a - frames_b) ** 2
    rmse = float(np.sqrt(np.mean(diff_sq)))
    per_frame_rmse = np.sqrt(np.mean(diff_sq, axis=(1, 2, 3)))
    max_frame_rmse = float(np.max(per_frame_rmse))
    ok = math.isfinite(rmse) and math.isfinite(max_frame_rmse) and rmse <= 0.08 and max_frame_rmse <= 0.12
    return {
        "ok": ok,
        "detail": (
            f"video codec={meta_a['codec']} fps={meta_a['r_frame_rate']} "
            f"frames={frames_a.shape[0]} {meta_a['width']}x{meta_a['height']} "
            f"rmse={rmse:.4f} max_frame_rmse={max_frame_rmse:.4f}"
        ),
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
