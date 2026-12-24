#!/usr/bin/python3 -I
"""inspect TOOL [options] FILE...: a confined read-only evidence tool on files directly in
/cua/sub, /cua/ref or /cua/models (shown as sub/NAME, ref/NAME, models/NAME).
Links are never followed (opened via directory fd + O_NOFOLLOW + regular-file check).
TOOL: ls head tail cat wc diff cmp file identify md5sum grep imgcmp meshcmp ccx-log"""
from __future__ import annotations

import array
import json
import math
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

STANDARD_TOOLS = {"ls", "head", "tail", "cat", "wc", "diff", "cmp", "file", "identify", "md5sum", "grep"}
ALL_TOOLS = STANDARD_TOOLS | {"imgcmp", "meshcmp", "ccx-log"}
DEFAULT_ROOTS = ("/cua/sub", "/cua/ref", "/cua/models")
DEFAULT_CCX_LOG = "/cua/home-obs/ccx-runs.log"
BROKER_SOCKET = "/cua/broker/sock"
MAX_BYTES = 256 * 2**20
IMG_TOL = 0.02
IMG_FUZZ = "10%"
IMG_CODER = {".png": "png", ".tga": "tga", ".gif": "gif"}
IMG_ENV_PATH = "/usr/bin:/bin"
# Flags that could ask external tools (grep, diff, identify, ls) to follow symlinks or read arbitrary host paths.
BLOCKED_FLAG_PREFIXES = (
    "-f", "--file", "--from-file", "--exclude-from", "-X",
    "--ignore-file", "@",
)
_REAL_RE = re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?$")
_INT_RE = re.compile(r"^[-+]?\d+$")
_FLOAT_RTOL = 1e-3
_FLOAT_ATOL = 1e-6


def _is_disallowed_option(tool: str, arg: str) -> bool:
    if any(arg.startswith(pfx) for pfx in BLOCKED_FLAG_PREFIXES):
        return True
    if tool == "ls" and (arg in ("-L", "--dereference") or re.match(r"^-[^-]*L", arg)):
        return True
    return bool(tool == "grep" and re.match(r"^-[^-]*f", arg))


def _broker_allow_sub_read(name: str, sock_path: str = BROKER_SOCKET) -> bool:
    """Ask the root CUA broker to add o+r on a submission-owned 0600 regular file in /cua/sub."""
    if not name or "/" in name or name in (".", "..") or not os.path.exists(sock_path):
        return False
    devnull = os.open(os.devnull, os.O_RDWR)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(5.0)
        s.connect(sock_path)
        payload = json.dumps({"op": "allow-sub-read", "args": [name], "cwd": "/cua/sub"}).encode()
        s.sendmsg([payload], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [devnull, devnull, devnull]).tobytes())])
        buf = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        return int(json.loads(buf.decode()).get("rc", 1)) == 0
    except (OSError, ValueError, KeyError):
        return False
    finally:
        s.close()
        os.close(devnull)


def _open_confined_regular(root: str, name: str, max_bytes: int = MAX_BYTES,
                           sub_root: str = DEFAULT_ROOTS[0]) -> tuple[bytes, os.stat_result] | None:
    """Open `name` directly inside `root` without following symlinks on either `root` or `name`.
    For `/cua/sub`, falls back to the root CUA broker when the submission wrote an owner-only 0600
    regular file (e.g. via mkstemp + atomic rename).
    Returns (bytes, stat_result), None if missing, or raises ValueError on confinement/type violation."""
    if not name or "/" in name or name in (".", ".."):
        raise ValueError(f"invalid file name: {name!r}")
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise ValueError(f"cannot open root {root}: {e.strerror}") from e
    try:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        except FileNotFoundError:
            return None
        except PermissionError as e:
            if root == sub_root and _broker_allow_sub_read(name):
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
                except FileNotFoundError:
                    return None
                except OSError as e2:
                    raise ValueError(f"{root}/{name}: {e2.strerror} (links are not followed)") from e2
            else:
                raise ValueError(f"{root}/{name}: {e.strerror} (links are not followed)") from e
        except OSError as e:
            raise ValueError(f"{root}/{name}: {e.strerror} (links are not followed)") from e
        with os.fdopen(fd, "rb") as fi:
            st = os.fstat(fi.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
                raise ValueError(f"{root}/{name}: not a regular file, or larger than {max_bytes} bytes")
            return fi.read(max_bytes + 1), st
    finally:
        os.close(dir_fd)


def _resolve_root_file(arg: str, cwd: str, roots: tuple[str, ...]) -> tuple[str, str] | None:
    """If `arg` refers to a direct child of one of `roots`, return (root, name); else None."""
    p = os.path.normpath(os.path.join(cwd, arg))
    parent, name = os.path.split(p)
    if parent in roots and name and "/" not in name and name not in (".", ".."):
        return parent, name
    return None


def _stage_file(arg: str, cwd: str, td: str, roots: tuple[str, ...]) -> tuple[str, bytes | None]:
    """Copy a single confined file into `td/<side>/<name>`, preserving original timestamps."""
    rf = _resolve_root_file(arg, cwd, roots)
    if rf is None:
        raise ValueError(f"inspect: {arg}: only files directly in {', '.join(roots)}")
    parent, name = rf
    side = os.path.basename(parent)
    opened = _open_confined_regular(parent, name, sub_root=roots[0] if roots else DEFAULT_ROOTS[0])
    dst_dir = os.path.join(td, side)
    os.makedirs(dst_dir, exist_ok=True)
    rel = os.path.join(side, name)
    if opened is not None:
        data, st = opened
        dst = os.path.join(td, rel)
        with open(dst, "wb") as fo:
            fo.write(data)
        try:
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        return rel, data
    return rel, None


def _coder_arg(rel: str) -> str:
    suf = Path(rel).suffix.lower()
    coder = IMG_CODER.get(suf)
    return f"{coder}:{rel}" if coder else rel


def _parse_ppm(data: bytes) -> tuple[int, int, bytes] | None:
    """Parse binary P6 PPM bytes into (width, height, rgb_bytes)."""
    if not data.startswith(b"P6"):
        return None
    idx = 2
    n = len(data)
    toks: list[int] = []
    while len(toks) < 3:
        while idx < n and data[idx] in b" \t\r\n":
            idx += 1
        if idx >= n:
            return None
        if data[idx:idx + 1] == b"#":
            nl = data.find(b"\n", idx)
            if nl < 0:
                return None
            idx = nl + 1
            continue
        start = idx
        while idx < n and data[idx] not in b" \t\r\n":
            idx += 1
        try:
            toks.append(int(data[start:idx]))
        except ValueError:
            return None
    idx += 1  # single whitespace separator after maxval
    w, h, _maxv = toks
    if w <= 0 or h <= 0 or idx + w * h * 3 > n:
        return None
    return w, h, data[idx:idx + w * h * 3]


def _bottom_annotation_check(img_a: str, img_b: str, coder: str, w: int, h: int, td: str, env: dict[str, str]) -> str | None:
    """Check that single-frame cgx hardcopies retain:
      1. Bottom annotation band (lower frame, left axes, right scale/ruler, filename),
      2. Scale ruler foreground ink strictly above the bottom viewport frame border (so the frame
         line cannot mask a missing ruler), and
      3. High-contrast model contour/edge lines inside the drawing area (catching Toggle Model
         Edges off despite <2% global pixel change).
    Uses small spatial tolerance (+-2..3 px) and antialiasing contrast checks so mild clean-room
    font/rasterization/AA differences still pass."""
    if w < 200 or h < 200:
        return None
    band_y = int(h * 0.85)
    band_h = h - band_y
    if band_h < 20:
        return None
    ppms = []
    for rel in (img_a, img_b):
        try:
            r = subprocess.run(
                ["convert", f"{coder}:{rel}[0]", "-depth", "8", "-colorspace", "sRGB", "ppm:-"],
                check=False, cwd=td, capture_output=True, timeout=30, env=env,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if r.returncode != 0 or not r.stdout:
            return None
        parsed = _parse_ppm(r.stdout)
        if parsed is None:
            return None
        ppms.append(parsed)
    (wa, ha, rgb_a), (wb, hb, rgb_b) = ppms
    if (wa, ha) != (wb, hb) or wa < 200 or ha < 200:
        return None
    # Sample background color from the bottom-left margin pixel of each image.
    off_bg = ((ha - 4) * wa + min(4, wa - 1)) * 3
    bg_a = (rgb_a[off_bg], rgb_a[off_bg + 1], rgb_a[off_bg + 2])
    bg_b = (rgb_b[off_bg], rgb_b[off_bg + 1], rgb_b[off_bg + 2])
    thr = 26
    half_x = wa // 2
    split_y = band_y + int(band_h * 0.52)
    cell = 16
    row_stride = wa * 3

    def scan_bottom(rgb: bytes, bg: tuple[int, int, int]) -> tuple[dict[str, int], set[tuple[int, int]]]:
        br, bgc, bb = bg
        counts = {"top_left": 0, "top_right": 0, "bottom_text": 0}
        cells: set[tuple[int, int]] = set()
        for yy in range(band_y, ha):
            row = yy * row_stride
            cy = (yy - band_y) // cell
            for xx in range(wa):
                o = row + xx * 3
                if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                    cells.add((xx // cell, cy))
                    if yy >= split_y:
                        counts["bottom_text"] += 1
                    elif xx < half_x:
                        counts["top_left"] += 1
                    else:
                        counts["top_right"] += 1
        return counts, cells

    counts_a, cells_a = scan_bottom(rgb_a, bg_a)
    counts_b, cells_b = scan_bottom(rgb_b, bg_b)
    for region in ("top_left", "top_right", "bottom_text"):
        ref_n = counts_b[region]
        sub_n = counts_a[region]
        if ref_n >= 25 and sub_n < max(10, int(0.35 * ref_n)):
            return f"missing bottom annotation ink in {region} (sub={sub_n} px, ref={ref_n} px)"
    if len(cells_b) >= 4:
        covered = sum(
            1 for cx, cy in cells_b
            if any((cx + dx, cy + dy) in cells_a for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        )
        recall = covered / len(cells_b)
        if recall < 0.60:
            return f"missing bottom annotation layout ({covered}/{len(cells_b)} ref cells covered)"

    # 2. Localized ruler ink check strictly above the bottom viewport frame border.
    draw_x0 = int(wa * 0.22)
    draw_x1 = max(draw_x0 + 20, wa - 12)
    draw_w = draw_x1 - draw_x0
    br_b, bg_b_g, bb_b = bg_b
    br_a, bg_a_g, bb_a = bg_a
    frame_y = split_y
    for yy in range(int(ha * 0.84), min(ha - 4, int(ha * 0.96))):
        row = yy * row_stride
        fg_cnt = 0
        for xx in range(draw_x0, draw_x1):
            o = row + xx * 3
            if abs(rgb_b[o] - br_b) > thr or abs(rgb_b[o + 1] - bg_b_g) > thr or abs(rgb_b[o + 2] - bb_b) > thr:
                fg_cnt += 1
        if fg_cnt >= int(0.55 * draw_w):
            frame_y = yy
            break

    ruler_y0 = int(ha * 0.78)
    ruler_y1 = max(ruler_y0, frame_y - 3)
    ruler_x0 = half_x
    ruler_x1 = draw_x1
    if ruler_y1 > ruler_y0 + 6 and ruler_x1 > ruler_x0 + 20:
        rw = ruler_x1 - ruler_x0
        rh = ruler_y1 - ruler_y0
        sub_fg = bytearray(rw * rh)
        sub_ruler_n = 0
        ref_ruler_pts: list[tuple[int, int]] = []
        for dy in range(rh):
            yy = ruler_y0 + dy
            row = yy * row_stride
            drow = dy * rw
            for dx in range(rw):
                o = row + (ruler_x0 + dx) * 3
                if abs(rgb_a[o] - br_a) > thr or abs(rgb_a[o + 1] - bg_a_g) > thr or abs(rgb_a[o + 2] - bb_a) > thr:
                    sub_fg[drow + dx] = 1
                    sub_ruler_n += 1
                if abs(rgb_b[o] - br_b) > thr or abs(rgb_b[o + 1] - bg_b_g) > thr or abs(rgb_b[o + 2] - bb_b) > thr:
                    ref_ruler_pts.append((dx, dy))
        ref_ruler_n = len(ref_ruler_pts)
        if ref_ruler_n >= 35:
            if sub_ruler_n < max(12, int(0.40 * ref_ruler_n)):
                return f"missing scale ruler ink above bottom frame (sub={sub_ruler_n} px, ref={ref_ruler_n} px)"
            unmatched_ruler = 0
            rad = 3
            for rx, ry in ref_ruler_pts:
                found = False
                y_lo = max(0, ry - rad)
                y_hi = min(rh - 1, ry + rad)
                x_lo = max(0, rx - rad)
                x_hi = min(rw - 1, rx + rad)
                for ny in range(y_lo, y_hi + 1):
                    nrow = ny * rw
                    for nx in range(x_lo, x_hi + 1):
                        if sub_fg[nrow + nx]:
                            found = True
                            break
                    if found:
                        break
                if not found:
                    unmatched_ruler += 1
            if unmatched_ruler >= 70 and unmatched_ruler / ref_ruler_n >= 0.30:
                return (
                    f"missing localized scale ruler feature above bottom frame "
                    f"({unmatched_ruler}/{ref_ruler_n} ref ink px unmatched)"
                )

    # 3. Localized model contour / edge check inside the drawing area (catches Toggle Model Edges off).
    edge_y0 = 12
    edge_y1 = max(edge_y0, frame_y - 4)
    if edge_y1 > edge_y0 + 30 and draw_x1 > draw_x0 + 30:
        light_bg = (br_b + bg_b_g + bb_b) >= 384
        ref_edges: list[tuple[int, int]] = []
        for yy in range(edge_y0, edge_y1):
            row = yy * row_stride
            for xx in range(draw_x0, draw_x1):
                o = row + xx * 3
                r, g, b = rgb_b[o], rgb_b[o + 1], rgb_b[o + 2]
                mx = r if r >= g and r >= b else (g if g >= b else b)
                mn = r if r <= g and r <= b else (g if g <= b else b)
                if mx - mn < 35 and ((light_bg and mx < 90) or (not light_bg and mn > 165)):
                    ref_edges.append((xx, yy))
        if len(ref_edges) >= 120:
            matched_edges = 0
            rad = 2
            for ex, ey in ref_edges:
                ok_edge = False
                y_lo = max(0, ey - rad)
                y_hi = min(ha - 1, ey + rad)
                x_lo = max(0, ex - rad)
                x_hi = min(wa - 1, ex + rad)
                for ny in range(y_lo, y_hi + 1):
                    nrow = ny * row_stride
                    for nx in range(x_lo, x_hi + 1):
                        o = nrow + nx * 3
                        r, g, b = rgb_a[o], rgb_a[o + 1], rgb_a[o + 2]
                        mx = r if r >= g and r >= b else (g if g >= b else b)
                        mn = r if r <= g and r <= b else (g if g <= b else b)
                        if mx - mn >= 40:
                            continue
                        if light_bg:
                            if mx < 105:
                                ok_edge = True
                                break
                            if mx < 165:
                                # Allow mild AA/blur darkening on thin 1px edges if a sharp dark ridge exists locally.
                                lum = (r + g + b) // 3
                                nb_max = lum
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kl = (rgb_a[ko] + rgb_a[ko + 1] + rgb_a[ko + 2]) // 3
                                        if kl > nb_max:
                                            nb_max = kl
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kl = (rgb_a[ko] + rgb_a[ko + 1] + rgb_a[ko + 2]) // 3
                                    if kl > nb_max:
                                        nb_max = kl
                                if nb_max - lum >= 30:
                                    ok_edge = True
                                    break
                        else:
                            if mn > 150:
                                ok_edge = True
                                break
                            if mn > 90:
                                lum = (r + g + b) // 3
                                nb_min = lum
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kl = (rgb_a[ko] + rgb_a[ko + 1] + rgb_a[ko + 2]) // 3
                                        if kl < nb_min:
                                            nb_min = kl
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kl = (rgb_a[ko] + rgb_a[ko + 1] + rgb_a[ko + 2]) // 3
                                    if kl < nb_min:
                                        nb_min = kl
                                if lum - nb_min >= 30:
                                    ok_edge = True
                                    break
                    if ok_edge:
                        break
                if ok_edge:
                    matched_edges += 1
            if matched_edges / len(ref_edges) < 0.55:
                return (
                    f"missing model edge contours in drawing area "
                    f"({matched_edges}/{len(ref_edges)} ref contour px matched)"
                )
    return None


def _gif_loop_count(rel: str, td: str, env: dict[str, str]) -> int | None:
    r = subprocess.run(
        ["identify", "-verbose", f"gif:{rel}"],
        check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
    )
    if r.returncode != 0:
        return None
    m = re.search(r"^\s*Iterations:\s*(\d+)\s*$", r.stdout, re.M)
    return int(m.group(1)) if m else 1


def run_imgcmp(args: list[str], cwd: str, td: str, roots: tuple[str, ...]) -> tuple[int, str]:
    """Validate both images with strict decoding and compare decoded pixels (same 10% fuzz / 2% tol
    as gui_grade.py), all GIF frames/delays/loops, and bottom annotation presence. Catches truncated
    images, wrong dimensions, missing annotations, and wrong/flat-color drawings."""
    if len(args) != 2:
        return 2, "usage: inspect imgcmp /cua/sub/FILE /cua/ref/FILE\n"
    rel_a, data_a = _stage_file(args[0], cwd, td, roots)
    rel_b, data_b = _stage_file(args[1], cwd, td, roots)
    if data_a is None or not data_a:
        return 1, f"PIXEL_FAIL: {rel_a} missing or empty\n"
    if data_b is None or not data_b:
        return 1, f"PIXEL_FAIL: {rel_b} missing or empty\n"
    suf_a, suf_b = Path(rel_a).suffix.lower(), Path(rel_b).suffix.lower()
    if suf_a not in IMG_CODER and suf_a != ".ps":
        return 1, f"PIXEL_FAIL: unsupported image format {suf_a or '(none)'}\n"
    if suf_a != suf_b:
        return 1, f"PIXEL_FAIL: format mismatch {suf_a} != {suf_b}\n"
    env = {"PATH": IMG_ENV_PATH, "LC_ALL": "C", "HOME": td}
    img_a, img_b = rel_a, rel_b
    coder = IMG_CODER.get(suf_a, "png")
    try:
        if suf_a == ".ps":
            for src_rel, dst_name in ((rel_a, "a.png"), (rel_b, "b.png")):
                r = subprocess.run(
                    ["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m", "-r72",
                     f"-sOutputFile={dst_name}", src_rel],
                    check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
                )
                if r.returncode != 0 or not Path(td, dst_name).is_file():
                    return 1, f"PIXEL_FAIL: {src_rel} PostScript failed to render\n"
            img_a, img_b = "a.png", "b.png"
        id_fmt = "%m %w %h %T\n" if suf_a == ".gif" else "%m %w %h\n"
        dims: list[tuple[str, int, int, int, list[tuple[int, int]], list[str]]] = []
        for label, rel in ((rel_a, img_a), (rel_b, img_b)):
            r = subprocess.run(
                ["identify", "-regard-warnings", "+ping", "-format", id_fmt, f"{coder}:{rel}"],
                check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
            )
            lines = [line.strip() for line in r.stdout.splitlines() if line.strip()]
            if r.returncode != 0 or not lines:
                err = (r.stderr or r.stdout).strip().splitlines()[:2]
                return 1, f"PIXEL_FAIL: {label} failed strict decode: {' | '.join(err)}\n"
            frame_dims: list[tuple[int, int]] = []
            delays: list[str] = []
            fmt0 = ""
            for ln in lines:
                parts = ln.split()
                if len(parts) < 3:
                    return 1, f"PIXEL_FAIL: {label} unreadable geometry\n"
                fmt0 = fmt0 or parts[0]
                frame_dims.append((int(parts[1]), int(parts[2])))
                delays.append(parts[3] if len(parts) > 3 else "0")
            dims.append((fmt0, frame_dims[0][0], frame_dims[0][1], len(lines), frame_dims, delays))
        (fmt_a, wa, ha, frames_a, fdims_a, delays_a), (fmt_b, wb, hb, frames_b, fdims_b, delays_b) = dims
        if frames_a != frames_b:
            return 1, f"PIXEL_DIFF: {rel_a} has {frames_a} frame(s) != {rel_b} {frames_b} frame(s)\n"
        if (fmt_a, fdims_a) != (fmt_b, fdims_b):
            return 1, f"PIXEL_DIFF: {rel_a} ({fmt_a} {wa}x{ha}) != {rel_b} ({fmt_b} {wb}x{hb})\n"
        if data_a == data_b:
            return 0, f"PIXEL_MATCH: {fmt_a} {wa}x{ha} 0 px differ (0.00%, byte-identical)\n"
        if suf_a == ".gif" and frames_a > 1:
            if delays_a != delays_b:
                return 1, f"PIXEL_DIFF: GIF frame delays {delays_a} != {delays_b}\n"
            la = _gif_loop_count(img_a, td, env)
            lb = _gif_loop_count(img_b, td, env)
            if la is None or lb is None:
                return 1, "PIXEL_FAIL: GIF metadata unreadable\n"
            if la != lb:
                return 1, f"PIXEL_DIFF: GIF loop count {la} != {lb}\n"
        worst_px, worst_frac, worst_idx = 0.0, 0.0, 0
        for idx in range(frames_a):
            fw, fh = fdims_a[idx]
            r = subprocess.run(
                ["compare", "-metric", "AE", "-fuzz", IMG_FUZZ, f"{coder}:{img_a}[{idx}]", f"{coder}:{img_b}[{idx}]", "null:"],
                check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
            )
            tok = (r.stderr or "").strip().split()
            try:
                diff_px = float(tok[0])
            except (IndexError, ValueError):
                return 1, f"PIXEL_FAIL: compare error: {(r.stderr or r.stdout).strip()[:200]}\n"
            frac = diff_px / max(1, fw * fh)
            if frac > worst_frac:
                worst_px, worst_frac, worst_idx = diff_px, frac, idx
    except subprocess.TimeoutExpired:
        return 1, "PIXEL_FAIL: timed out\n"
    if worst_frac > IMG_TOL:
        tag = f" frame {worst_idx}/{frames_a}" if frames_a > 1 else ""
        return 1, (
            f"PIXEL_DIFF: {fmt_a} {wa}x{ha}{tag} {int(worst_px)} px differ ({worst_frac:.2%}, fuzz={IMG_FUZZ}, tol={IMG_TOL:.0%})\n"
        )
    if frames_a == 1:
        ann_err = _bottom_annotation_check(img_a, img_b, coder, wa, ha, td, env)
        if ann_err:
            return 1, f"PIXEL_DIFF: {fmt_a} {wa}x{ha} {ann_err}\n"
    tag = f" ({frames_a} frames)" if frames_a > 1 else ""
    return 0, (
        f"PIXEL_MATCH: {fmt_a} {wa}x{ha}{tag} {int(worst_px)} px differ ({worst_frac:.2%}, fuzz={IMG_FUZZ}, tol={IMG_TOL:.0%})\n"
    )


def _to_float(tok: str) -> float:
    v = float(tok.replace("D", "E").replace("d", "e"))
    return 0.0 if v == 0.0 else v


def _floats_close(a: float, b: float) -> bool:
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    if a == b:
        return True
    return abs(a - b) <= max(_FLOAT_ATOL, _FLOAT_RTOL * max(abs(a), abs(b)))


def _is_generate_set_header(hdr: str) -> bool:
    if not hdr.startswith(("*NSET", "*ELSET")):
        return False
    return "GENERATE" in [p.strip() for p in hdr.split(",")[1:]]


def _is_set_header(hdr: str) -> bool:
    return hdr.startswith(("*NSET", "*ELSET")) and not _is_generate_set_header(hdr)


def _is_float_section(hdr: str) -> bool:
    return hdr.startswith(("*NODE", "*CLOAD", "*BOUNDARY")) or hdr == ""


def _allows_continuation(hdr: str) -> bool:
    """Only *ELEMENT connectivity records span multiple lines via trailing commas; headerless
    .bou/.frc files and *BOUNDARY/*CLOAD/*NODE records are one independent record per physical line
    (a trailing comma in .bou like '1, 1, , ' indicates an omitted optional field, not a continuation)."""
    return hdr.startswith("*ELEMENT")


def _abq_sections(text: str) -> list[tuple[str, list[str]]]:
    """Parse an Abaqus/ccx mesh or BC file into (section_header, records).
    - *NSET / *ELSET sections yield individual integer/name tokens (immune to line breaks and
      trailing commas).
    - *ELEMENT sections join trailing-comma continuation lines while preserving connectivity order.
    - Other sections (*NODE, *BOUNDARY, *CLOAD, headerless .bou/.frc) emit one record per physical
      line, preserving empty optional fields."""
    sections: list[tuple[str, list[str]]] = []
    cur_hdr = ""
    cur_recs: list[str] = []
    buf = ""

    def _norm_commas(s: str) -> str:
        return re.sub(r"\s*,\s*", ", ", re.sub(r"\s+", " ", s).strip()).rstrip(" ")

    def flush_section() -> None:
        nonlocal cur_hdr, cur_recs, buf
        if buf:
            cur_recs.append(_norm_commas(buf))
            buf = ""
        if cur_hdr or cur_recs:
            sections.append((cur_hdr, cur_recs))
        cur_recs = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("**"):
            continue
        if line.startswith("*"):
            flush_section()
            cur_hdr = _norm_commas(line.upper())
            continue
        if _is_set_header(cur_hdr):
            cur_recs.extend(tok for tok in re.split(r"[,\s]+", line) if tok)
            continue
        if _is_generate_set_header(cur_hdr):
            cur_recs.append(_norm_commas(line.rstrip().rstrip(",")))
            continue
        if _allows_continuation(cur_hdr):
            buf = f"{buf} {line}" if buf else line
            if not line.endswith(","):
                cur_recs.append(_norm_commas(buf))
                buf = ""
        else:
            cur_recs.append(_norm_commas(line))
    flush_section()
    return sections


def _abq_record_fields(rec: str) -> list[str]:
    return [f.strip() for f in rec.split(",")]


def _abq_field_pair_ok(fa: str, fb: str, allow_float_on_int: bool) -> bool:
    if fa == fb:
        return True
    if _INT_RE.match(fa) and _INT_RE.match(fb) and not allow_float_on_int:
        return int(fa) == int(fb)
    if _REAL_RE.match(fa) and _REAL_RE.match(fb):
        is_float_field = allow_float_on_int or not (_INT_RE.match(fa) and _INT_RE.match(fb))
        if is_float_field:
            return _floats_close(_to_float(fa), _to_float(fb))
    return False


def _abq_records_match(rec_a: str, rec_b: str, hdr: str) -> bool:
    fa, fb = _abq_record_fields(rec_a), _abq_record_fields(rec_b)
    if len(fa) != len(fb):
        return False
    float_sec = _is_float_section(hdr)
    for idx, (xa, xb) in enumerate(zip(fa, fb)):
        # Node/element ID (field 0) and DOF indices in *BOUNDARY/*CLOAD are integers; remaining fields in float sections are floats.
        allow_float = float_sec and (
            (hdr.startswith("*NODE") and idx >= 1)
            or (hdr.startswith("*CLOAD") and idx >= 2)
            or (hdr.startswith("*BOUNDARY") and idx >= 3)
            or (hdr == "" and idx >= 2)
        )
        if not _abq_field_pair_ok(xa, xb, allow_float):
            return False
    return True


def _abq_record_key(rec: str, hdr: str) -> tuple[str, ...]:
    fields = _abq_record_fields(rec)
    if hdr.startswith("*NODE") and fields:
        return (fields[0],)
    if hdr.startswith("*CLOAD") and len(fields) >= 2:
        return (fields[0], fields[1])
    if hdr.startswith("*BOUNDARY") and len(fields) >= 3:
        return (fields[0], fields[1], fields[2])
    if hdr == "" and len(fields) >= 2:
        return (fields[0], fields[1])
    return tuple(fields)


def _match_record_bags(ra: list[str], rb: list[str], key_fn, eq_fn) -> tuple[bool, list[str], list[str]]:
    """Match two unordered lists of records using exact Counter fast-path, then per-key tolerance matching."""
    ca, cb = Counter(ra), Counter(rb)
    if ca == cb:
        return True, [], []
    if len(ra) != len(rb):
        return False, list((ca - cb).elements())[:3], list((cb - ca).elements())[:3]
    rem_a = list((ca - cb).elements())
    rem_b = list((cb - ca).elements())
    buckets_b: dict[tuple[str, ...], list[str]] = {}
    for item in rem_b:
        buckets_b.setdefault(key_fn(item), []).append(item)
    unmatched_a: list[str] = []
    for item in rem_a:
        cand_list = buckets_b.get(key_fn(item))
        matched_idx = None
        if cand_list:
            for idx, target in enumerate(cand_list):
                if eq_fn(item, target):
                    matched_idx = idx
                    break
        if matched_idx is not None:
            cand_list.pop(matched_idx)
        else:
            unmatched_a.append(item)
    unmatched_b = [x for lst in buckets_b.values() for x in lst]
    return (not unmatched_a and not unmatched_b), unmatched_a[:3], unmatched_b[:3]


# Independent entity-definition commands that may reorder within a block; seto/setc delimit set
# scopes and stay order-sensitive commands.
_FBD_NAMED_DEFS = frozenset({
    "pnt", "line", "lcmb", "gsur", "surf", "body", "gbod", "valu", "nurl", "nurs", "shpe",
})
_FBD_REORDERABLE = _FBD_NAMED_DEFS | frozenset({"seta"})


def _fbd_line_key(line: str) -> tuple[str, ...]:
    toks = line.split()
    if len(toks) >= 2 and toks[0].lower() in _FBD_NAMED_DEFS:
        return (toks[0].lower(), toks[1])
    return tuple(toks)


def _fbd_lines_match(la: str, lb: str) -> bool:
    if la == lb:
        return True
    ta, tb = la.split(), lb.split()
    if len(ta) != len(tb):
        return False
    is_pnt = ta[0].lower() in ("pnt", "valu")
    for idx, (xa, xb) in enumerate(zip(ta, tb)):
        if xa == xb:
            continue
        if idx == 0 and xa.lower() == xb.lower():
            continue
        if (
            _REAL_RE.match(xa)
            and _REAL_RE.match(xb)
            and (is_pnt and idx >= 2 or not (_INT_RE.match(xa) and _INT_RE.match(xb)))
            and _floats_close(_to_float(xa), _to_float(xb))
        ):
            continue
        return False
    return True


_FBD_DEF_NAMESPACE = {
    "valu": "valu",
    "pnt": "pnt",
    "line": "line",
    "lcmb": "line",
    "nurl": "line",
    "shpe": "shpe",
    "nurs": "shpe",
    "surf": "surf",
    "gsur": "surf",
    "body": "body",
    "gbod": "body",
}
_FBD_SETA_NS = {"p": "pnt", "l": "line", "c": "line", "s": "surf", "b": "body", "S": "shpe", "v": "valu"}


def _fbd_dependency_violation(text: str) -> str | None:
    """Verify define-before-use dependency order in an .fbd file: every entity defined in the file
    that is referenced by a later geometry/set command (line -> pnt, lcmb -> line, surf/gsur -> line/shpe,
    body/gbod -> surf, seta -> entity) must be defined before it is referenced."""
    parsed: list[tuple[int, list[str]]] = []
    all_defined: set[tuple[str, str]] = set()
    for lineno, raw in enumerate(text.splitlines(), 1):
        s = re.sub(r"\s+", " ", raw.strip())
        if not s or s.startswith("#"):
            continue
        toks = s.split(" ")
        parsed.append((lineno, toks))
        head = toks[0].lower()
        ns = _FBD_DEF_NAMESPACE.get(head)
        if ns and len(toks) >= 2:
            all_defined.add((ns, toks[1]))
    seen: set[tuple[str, str]] = set()
    for lineno, toks in parsed:
        head = toks[0].lower()
        refs: list[tuple[str, str]] = []
        if head == "pnt":
            refs = [("valu", t) for t in toks[2:]]
        elif head == "line":
            refs = [("pnt", t) for t in toks[2:5] if not _REAL_RE.match(t)]
            refs += [("valu", t) for t in toks[2:]]
        elif head == "lcmb":
            refs = [("line", t) for t in toks[2:] if t not in ("+", "-", "ADD")]
        elif head == "nurl":
            refs = [("pnt", t) for t in toks[2:] if t not in ("+", "-", "ADD")]
        elif head == "shpe":
            refs = [("pnt", t) for t in toks[3:] if not _REAL_RE.match(t)]
        elif head == "nurs":
            refs = [(ns, t) for t in toks[2:] if t not in ("+", "-", "ADD") for ns in ("pnt", "line")]
        elif head == "surf":
            refs = [(ns, t) for t in toks[2:] if t.lower() not in ("+", "-", "add", "blend") for ns in ("line", "shpe")]
        elif head == "gsur":
            if len(toks) > 3 and toks[3].lower() != "blend":
                refs.append(("shpe", toks[3]))
            refs += [("line", t) for t in toks[4:] if t not in ("+", "-", "ADD")]
        elif head == "body":
            refs = [("surf", t) for t in toks[2:] if t not in ("+", "-", "ADD")]
        elif head == "gbod":
            refs = [("surf", t) for t in toks[3:] if t not in ("+", "-", "ADD")]
        elif head == "seta" and len(toks) >= 4:
            ns = _FBD_SETA_NS.get(toks[2])
            if ns:
                refs = [(ns, t) for t in toks[3:]]
        for ref in refs:
            if ref in all_defined and ref not in seen:
                label = f"{toks[0]} {toks[1]}" if len(toks) >= 2 else toks[0]
                return f"line {lineno}: '{label}' references {ref[0]} '{ref[1]}' before it is defined"
        ns = _FBD_DEF_NAMESPACE.get(head)
        if ns and len(toks) >= 2:
            seen.add((ns, toks[1]))
    return None


def _compare_fbd(text_a: str, text_b: str) -> tuple[int, str]:
    """Compare .fbd files: independent entity-definition blocks may permute while preserving
    multiplicity, define-before-use dependency order, and float tolerance on coordinates;
    order-sensitive commands stay in order."""
    def split_blocks(text: str) -> list[tuple[str, object]]:
        blocks: list[tuple[str, object]] = []
        bag: list[str] = []
        for raw in text.splitlines():
            s = re.sub(r"\s+", " ", raw.strip())
            if not s or s.startswith("#"):
                continue
            head = s.split(" ", 1)[0].lower()
            if head in _FBD_REORDERABLE:
                bag.append(s)
            else:
                if bag:
                    blocks.append(("bag", bag))
                    bag = []
                blocks.append(("cmd", s))
        if bag:
            blocks.append(("bag", bag))
        return blocks

    ba, bb = split_blocks(text_a), split_blocks(text_b)
    if len(ba) != len(bb):
        return 1, f"DIFF: fbd command structure differs ({len(ba)} blocks vs {len(bb)})\n"
    for idx, ((ka, va), (kb, vb)) in enumerate(zip(ba, bb), 1):
        if ka != kb:
            return 1, f"DIFF: block {idx} kind {ka} != {kb}\n"
        if ka == "cmd":
            if not _fbd_lines_match(str(va), str(vb)):
                return 1, f"DIFF: command block {idx}: '{va}' != '{vb}'\n"
        else:
            ok, only_a, only_b = _match_record_bags(list(va), list(vb), _fbd_line_key, _fbd_lines_match)
            if not ok:
                return 1, f"DIFF: entity block {idx} differs; sub_only={only_a} ref_only={only_b}\n"
            # Preserve relative order among repeated definitions of the same (namespace, name)
            # so overwriting `pnt A 1 0 0` then `pnt A 0 0 0` cannot swap final state.
            def _grouped_defs(lines_list: list[str]) -> dict[tuple[str, str], list[str]]:
                groups: dict[tuple[str, str], list[str]] = {}
                for ln in lines_list:
                    toks = ln.split()
                    if len(toks) >= 2:
                        ns = _FBD_DEF_NAMESPACE.get(toks[0].lower())
                        if ns:
                            groups.setdefault((ns, toks[1]), []).append(ln)
                return groups

            ga_defs = _grouped_defs(list(va))
            gb_defs = _grouped_defs(list(vb))
            for key, seq_b in gb_defs.items():
                if len(seq_b) > 1:
                    seq_a = ga_defs.get(key, [])
                    if len(seq_a) != len(seq_b) or not all(
                        _fbd_lines_match(la, lb) for la, lb in zip(seq_a, seq_b)
                    ):
                        return 1, f"DIFF: repeated definition order differs for {key[0]} '{key[1]}'\n"
    if _fbd_dependency_violation(text_b) is None:
        dep_err = _fbd_dependency_violation(text_a)
        if dep_err:
            return 1, f"DIFF: fbd dependency order: {dep_err}\n"
    return 0, f"MATCH: equivalent fbd records (reordered within independent blocks, {len(ba)} blocks)\n"


def run_meshcmp(args: list[str], cwd: str, td: str, roots: tuple[str, ...]) -> tuple[int, str]:
    """Record-aware comparison for exported mesh/BC/geometry files (.msh, .fbd, .fbb, .bou, .frc, .nam)."""
    if len(args) != 2:
        return 2, "usage: inspect meshcmp /cua/sub/FILE /cua/ref/FILE\n"
    rel_a, data_a = _stage_file(args[0], cwd, td, roots)
    rel_b, data_b = _stage_file(args[1], cwd, td, roots)
    if data_a is None:
        return 1, f"DIFF: {rel_a} missing\n"
    if data_b is None:
        return 1, f"DIFF: {rel_b} missing\n"
    if data_a == data_b:
        nlines = len(data_a.splitlines())
        return 0, f"MATCH: identical ({nlines} lines, {len(data_a)} bytes)\n"
    text_a = data_a.decode("latin-1")
    text_b = data_b.decode("latin-1")
    if Path(rel_a).suffix.lower() in (".fbd", ".fbb") or Path(rel_b).suffix.lower() in (".fbd", ".fbb"):
        return _compare_fbd(text_a, text_b)
    sa, sb = _abq_sections(text_a), _abq_sections(text_b)
    if [h for h, _ in sa] != [h for h, _ in sb]:
        return 1, f"DIFF: section headers differ: {[h for h, _ in sa][:5]} vs {[h for h, _ in sb][:5]}\n"
    total_recs = 0
    for (hdr, ra), (_, rb) in zip(sa, sb):
        total_recs += len(rb)
        if _is_set_header(hdr):
            ca, cb = Counter(ra), Counter(rb)
            if ca != cb:
                only_a = list((ca - cb).elements())[:5]
                only_b = list((cb - ca).elements())[:5]
                return 1, (f"DIFF: set {hdr} differs "
                           f"(sub={len(ra)} ids, ref={len(rb)} ids); sub_only={only_a} ref_only={only_b}\n")
            continue
        ok, only_a, only_b = _match_record_bags(
            ra, rb, lambda r, h=hdr: _abq_record_key(r, h), lambda x, y, h=hdr: _abq_records_match(x, y, h),
        )
        if not ok:
            return 1, (f"DIFF: section {hdr or '(top)'} differs "
                       f"(sub={len(ra)} recs, ref={len(rb)} recs); sub_only={only_a} ref_only={only_b}\n")
    return 0, f"MATCH: equivalent records (reordered/numeric-equal, {len(sb)} sections, {total_recs} records)\n"


def run_ccx_log(ccx_log_path: str = DEFAULT_CCX_LOG) -> tuple[int, str]:
    """Show trusted solver launch exit records written by run-submission-ccx / run-reference-ccx."""
    parent, name = os.path.split(ccx_log_path)
    try:
        opened = _open_confined_regular(parent, name, max_bytes=1 << 20)
    except ValueError as e:
        return 1, f"ccx-log error: {e}\n"
    if opened is None or not opened[0].strip():
        return 0, "(no ccx runs recorded yet)\n"
    return 0, opened[0].decode("utf-8", "replace")


def run_inspect(argv: list[str], cwd: str | None = None, roots: tuple[str, ...] = DEFAULT_ROOTS,
                ccx_log_path: str = DEFAULT_CCX_LOG) -> tuple[int, bytes, bytes]:
    cwd = cwd or os.getcwd()
    if len(argv) < 2 or argv[1] not in ALL_TOOLS:
        return 2, b"", (__doc__ + "\n").encode()
    tool = argv[1]
    if tool == "ccx-log":
        if len(argv) != 2:
            return 2, b"", b"usage: inspect ccx-log\n"
        rc, out = run_ccx_log(ccx_log_path)
        return rc, out.encode(), b""
    if len(argv) < 3:
        return 2, b"", (__doc__ + "\n").encode()
    td = tempfile.mkdtemp(prefix="inspect.", dir=os.environ.get("HOME") or None)
    try:
        if tool == "imgcmp":
            rc, out = run_imgcmp(argv[2:], cwd, td, roots)
            return rc, out.encode(), b""
        if tool == "meshcmp":
            rc, out = run_meshcmp(argv[2:], cwd, td, roots)
            return rc, out.encode(), b""
        args: list[str] = []
        for a in argv[2:]:
            if _is_disallowed_option(tool, a):
                return 2, b"", f"inspect: disallowed option {a!r}\n".encode()
            p = os.path.normpath(os.path.join(cwd, a))
            rf = _resolve_root_file(a, cwd, roots)
            if a.startswith("-") or (tool == "identify" and a.startswith("+")) or not ("/" in a or os.path.lexists(p)):
                args.append(a)
            elif p in roots and tool == "ls":
                args.append(p)
            elif rf is not None:
                rel, _ = _stage_file(a, cwd, td, roots)
                args.append(_coder_arg(rel) if tool == "identify" else rel)
            else:
                return 2, b"", f"inspect: {a}: only files directly in {', '.join(roots)}\n".encode()
        try:
            r = subprocess.run(
                [tool, *args], check=False, cwd=td, capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": td},
            )
            return r.returncode, r.stdout[:1 << 20], r.stderr[:1 << 16]
        except subprocess.TimeoutExpired:
            return 124, b"", b"inspect: timed out\n"
    except ValueError as e:
        return 2, b"", (str(e) + "\n").encode()
    finally:
        shutil.rmtree(td, ignore_errors=True)


def main() -> int:
    rc, out, err = run_inspect(sys.argv)
    if out:
        sys.stdout.buffer.write(out)
    if err:
        sys.stderr.buffer.write(err)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
