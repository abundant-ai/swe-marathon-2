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
_REAL_RE = re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eEdD][-+]?\d+)?$", re.ASCII)
_INT_RE = re.compile(r"^[-+]?\d+$", re.ASCII)
_CTRL_DELIM_RE = re.compile(r"[\x00\x0b\x0c\x1c-\x1f\x85\u2028\u2029]")
_FLOAT_RTOL = 1e-3
_FLOAT_ATOL = 1e-6


def _split_lines(text: str) -> list[str]:
    """Split text strictly on LF or CRLF (never VT/FF/FS/GS/RS/NEL/LS/PS or bare CR)."""
    if not text:
        return []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in lines]


def _has_invalid_ctrl_delim(text: str) -> bool:
    return bool(_CTRL_DELIM_RE.search(text) or "\r" in text.replace("\r\n", ""))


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


def _aa_residual_diff(rgb_a: bytes, rgb_b: bytes, w: int, h: int, thr: int = 26,
                      max_residual: int | None = None) -> tuple[int, float]:
    """Count pixels differing by > thr that are NOT explained by edge-local 3x3 antialiasing or
    1px subpixel rasterization shift. A differing pixel cand(x, y) is AA-explained iff it lies
    within [min_3x3(ref)-thr, max_3x3(ref)+thr] per channel AND either ref(x, y) lies within
    [min_3x3(cand)-thr, max_3x3(cand)+thr] or cand itself has genuine local 3x3 contrast (>=24),
    so flat-erased 1px lines still count as diffs while Gaussian/AA blur passes cleanly.
    When max_residual is set, aborts early once residual exceeds max_residual."""
    stride = w * 3
    residual = 0
    for yy in range(h):
        row = yy * stride
        if rgb_a[row:row + stride] == rgb_b[row:row + stride]:
            continue
        y0 = yy - 1 if yy > 0 else 0
        y1 = yy + 1 if yy + 1 < h else h - 1
        for xx in range(w):
            o = row + xx * 3
            ra, ga, ba = rgb_a[o], rgb_a[o + 1], rgb_a[o + 2]
            rb, gb, bb = rgb_b[o], rgb_b[o + 1], rgb_b[o + 2]
            if abs(ra - rb) <= thr and abs(ga - gb) <= thr and abs(ba - bb) <= thr:
                continue
            x0 = xx - 1 if xx > 0 else 0
            x1 = xx + 1 if xx + 1 < w else w - 1
            br_min = bg_min = bb_min = 255
            br_max = bg_max = bb_max = 0
            ar_min = ag_min = ab_min = 255
            ar_max = ag_max = ab_max = 0
            for ny in range(y0, y1 + 1):
                nrow = ny * stride
                for nx in range(x0, x1 + 1):
                    no = nrow + nx * 3
                    r2, g2, b2 = rgb_b[no], rgb_b[no + 1], rgb_b[no + 2]
                    if r2 < br_min:
                        br_min = r2
                    if r2 > br_max:
                        br_max = r2
                    if g2 < bg_min:
                        bg_min = g2
                    if g2 > bg_max:
                        bg_max = g2
                    if b2 < bb_min:
                        bb_min = b2
                    if b2 > bb_max:
                        bb_max = b2
                    r1, g1, b1 = rgb_a[no], rgb_a[no + 1], rgb_a[no + 2]
                    if r1 < ar_min:
                        ar_min = r1
                    if r1 > ar_max:
                        ar_max = r1
                    if g1 < ag_min:
                        ag_min = g1
                    if g1 > ag_max:
                        ag_max = g1
                    if b1 < ab_min:
                        ab_min = b1
                    if b1 > ab_max:
                        ab_max = b1
            a_in_b = (
                br_min - thr <= ra <= br_max + thr
                and bg_min - thr <= ga <= bg_max + thr
                and bb_min - thr <= ba <= bb_max + thr
            )
            if a_in_b:
                b_in_a = (
                    ar_min - thr <= rb <= ar_max + thr
                    and ag_min - thr <= gb <= ag_max + thr
                    and ab_min - thr <= bb <= ab_max + thr
                )
                a_contrast = (ar_max - ar_min) >= 24 or (ag_max - ag_min) >= 24 or (ab_max - ab_min) >= 24
                if b_in_a or a_contrast:
                    continue
            residual += 1
            if max_residual is not None and residual > max_residual:
                return residual, residual / max(1, w * h)
    return residual, residual / max(1, w * h)


def _decode_frame_ppm(rel: str, coder: str, idx: int, td: str, env: dict[str, str]) -> tuple[int, int, bytes] | None:
    try:
        r = subprocess.run(
            ["convert", f"{coder}:{rel}[{idx}]", "-depth", "8", "-colorspace", "sRGB", "ppm:-"],
            check=False, cwd=td, capture_output=True, timeout=30, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return _parse_ppm(r.stdout)


def _bottom_annotation_check(img_a: str, img_b: str, coder: str, w: int, h: int, td: str, env: dict[str, str],
                             ppms: list[tuple[int, int, bytes]] | None = None) -> str | None:
    """Check that single-frame cgx hardcopies retain:
      1. Bottom annotation band (lower frame, left axes, right scale/ruler, filename),
      2. Scale ruler foreground ink strictly above the bottom viewport frame border,
      3. Left-margin dataset header/extrema text and color legend bar (when present in ref), and
      4. Symmetric high-contrast model & element-edge contours inside the drawing area (catching
         both Toggle Model Edges off and Toggle Element Edges on/off mismatches).
    Uses small spatial tolerance (+-2..3 px) and AA ridge checks (over both light canvas and
    colored fringes) so mild clean-room font/rasterization/AA differences still pass."""
    if w < 200 or h < 200:
        return None
    band_y = int(h * 0.85)
    band_h = h - band_y
    if band_h < 20:
        return None
    if ppms is None:
        ppms = []
        for rel in (img_a, img_b):
            parsed = _decode_frame_ppm(rel, coder, 0, td, env)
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

    # 3. Left-margin dataset header/extrema text and color legend bar (when present in ref).
    leg_x1 = max(20, int(wa * 0.23))
    hdr_y1 = max(20, int(ha * 0.28))

    def scan_rect(rgb: bytes, bg: tuple[int, int, int], x0: int, x1: int, y0: int, y1: int) -> tuple[int, set[tuple[int, int]]]:
        br, bgc, bb = bg
        cnt = 0
        cells: set[tuple[int, int]] = set()
        for yy in range(y0, y1):
            row = yy * row_stride
            cy = (yy - y0) // cell
            for xx in range(x0, x1):
                o = row + xx * 3
                if abs(rgb[o] - br) > thr or abs(rgb[o + 1] - bgc) > thr or abs(rgb[o + 2] - bb) > thr:
                    cnt += 1
                    cells.add(((xx - x0) // cell, cy))
        return cnt, cells

    hdr_sub_n, hdr_sub_cells = scan_rect(rgb_a, bg_a, 0, leg_x1, 0, hdr_y1)
    hdr_ref_n, hdr_ref_cells = scan_rect(rgb_b, bg_b, 0, leg_x1, 0, hdr_y1)
    if hdr_ref_n >= 25:
        if hdr_sub_n < max(10, int(0.40 * hdr_ref_n)):
            return f"missing dataset header/extrema ink (sub={hdr_sub_n} px, ref={hdr_ref_n} px)"
        if len(hdr_ref_cells) >= 3:
            covered = sum(
                1 for cx, cy in hdr_ref_cells
                if any((cx + dx, cy + dy) in hdr_sub_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            )
            if covered / len(hdr_ref_cells) < 0.65:
                return f"missing dataset header/extrema layout ({covered}/{len(hdr_ref_cells)} ref cells covered)"

    bar_sub_n, bar_sub_cells = scan_rect(rgb_a, bg_a, 0, leg_x1, hdr_y1, band_y)
    bar_ref_n, bar_ref_cells = scan_rect(rgb_b, bg_b, 0, leg_x1, hdr_y1, band_y)
    if bar_ref_n >= 40:
        if bar_sub_n < max(15, int(0.40 * bar_ref_n)):
            return f"missing color legend bar ink (sub={bar_sub_n} px, ref={bar_ref_n} px)"
        if len(bar_ref_cells) >= 4:
            covered = sum(
                1 for cx, cy in bar_ref_cells
                if any((cx + dx, cy + dy) in bar_sub_cells for dx in (-1, 0, 1) for dy in (-1, 0, 1))
            )
            if covered / len(bar_ref_cells) < 0.60:
                return f"missing color legend bar layout ({covered}/{len(bar_ref_cells)} ref cells covered)"

    # 4. Symmetric model & element-edge contour check inside the drawing area.
    edge_x0 = draw_x0 + 4
    edge_x1 = max(edge_x0 + 20, draw_x1 - 4)
    edge_y0 = 16
    edge_y1 = max(edge_y0, frame_y - 6)
    if edge_y1 > edge_y0 + 30 and edge_x1 > edge_x0 + 30:
        light_bg = (br_b + bg_b_g + bb_b) >= 384

        def extract_contours(rgb: bytes) -> list[tuple[int, int]]:
            pts: list[tuple[int, int]] = []
            for yy in range(edge_y0, edge_y1):
                row = yy * row_stride
                for xx in range(edge_x0, edge_x1):
                    o = row + xx * 3
                    r, g, b = rgb[o], rgb[o + 1], rgb[o + 2]
                    mx = r if r >= g and r >= b else (g if g >= b else b)
                    mn = r if r <= g and r <= b else (g if g <= b else b)
                    if mx - mn < 35 and ((light_bg and mx < 90) or (not light_bg and mn > 165)):
                        pts.append((xx, yy))
            return pts

        def count_unmatched(src_pts: list[tuple[int, int]], dst_rgb: bytes) -> int:
            unmatched = 0
            rad = 2
            for ex, ey in src_pts:
                ok_edge = False
                y_lo = max(0, ey - rad)
                y_hi = min(ha - 1, ey + rad)
                x_lo = max(0, ex - rad)
                x_hi = min(wa - 1, ex + rad)
                for ny in range(y_lo, y_hi + 1):
                    nrow = ny * row_stride
                    for nx in range(x_lo, x_hi + 1):
                        o = nrow + nx * 3
                        r, g, b = dst_rgb[o], dst_rgb[o + 1], dst_rgb[o + 2]
                        mx = r if r >= g and r >= b else (g if g >= b else b)
                        mn = r if r <= g and r <= b else (g if g <= b else b)
                        if light_bg:
                            if mx - mn < 40 and mx < 105:
                                ok_edge = True
                                break
                            lum = (r + g + b) // 3
                            if lum < 165:
                                nb_max_lum = lum
                                nb_max_ch = mx
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                        kl = (kr + kg + kb) // 3
                                        kmx = kr if kr >= kg and kr >= kb else (kg if kg >= kb else kb)
                                        if kl > nb_max_lum:
                                            nb_max_lum = kl
                                        if kmx > nb_max_ch:
                                            nb_max_ch = kmx
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                    kl = (kr + kg + kb) // 3
                                    kmx = kr if kr >= kg and kr >= kb else (kg if kg >= kb else kb)
                                    if kl > nb_max_lum:
                                        nb_max_lum = kl
                                    if kmx > nb_max_ch:
                                        nb_max_ch = kmx
                                if nb_max_lum - lum >= 25 or (mx - mn >= 40 and nb_max_ch - mx >= 45):
                                    ok_edge = True
                                    break
                        else:
                            if mx - mn < 40 and mn > 150:
                                ok_edge = True
                                break
                            lum = (r + g + b) // 3
                            if lum > 90:
                                nb_min_lum = lum
                                nb_min_ch = mn
                                for ky in (max(0, ny - 2), min(ha - 1, ny + 2)):
                                    krow = ky * row_stride
                                    for kx in (max(0, nx - 2), nx, min(wa - 1, nx + 2)):
                                        ko = krow + kx * 3
                                        kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                        kl = (kr + kg + kb) // 3
                                        kmn = kr if kr <= kg and kr <= kb else (kg if kg <= kb else kb)
                                        if kl < nb_min_lum:
                                            nb_min_lum = kl
                                        if kmn < nb_min_ch:
                                            nb_min_ch = kmn
                                for kx in (max(0, nx - 2), min(wa - 1, nx + 2)):
                                    ko = nrow + kx * 3
                                    kr, kg, kb = dst_rgb[ko], dst_rgb[ko + 1], dst_rgb[ko + 2]
                                    kl = (kr + kg + kb) // 3
                                    kmn = kr if kr <= kg and kr <= kb else (kg if kg <= kb else kb)
                                    if kl < nb_min_lum:
                                        nb_min_lum = kl
                                    if kmn < nb_min_ch:
                                        nb_min_ch = kmn
                                if lum - nb_min_lum >= 25 or (mx - mn >= 40 and mn - nb_min_ch >= 45):
                                    ok_edge = True
                                    break
                    if ok_edge:
                        break
                if not ok_edge:
                    unmatched += 1
            return unmatched

        ref_edges = extract_contours(rgb_b)
        if len(ref_edges) >= 120:
            unmatched_ref = count_unmatched(ref_edges, rgb_a)
            matched_ref = len(ref_edges) - unmatched_ref
            if (matched_ref / len(ref_edges) < 0.55
                    or (unmatched_ref >= 250 and unmatched_ref / len(ref_edges) >= 0.20)):
                return (
                    f"missing model/element edge contours in drawing area "
                    f"({matched_ref}/{len(ref_edges)} ref contour px matched)"
                )
        sub_edges = extract_contours(rgb_a)
        if len(sub_edges) >= 120:
            unmatched_sub = count_unmatched(sub_edges, rgb_b)
            matched_sub = len(sub_edges) - unmatched_sub
            if (matched_sub / len(sub_edges) < 0.55
                    or (unmatched_sub >= 250 and unmatched_sub / len(sub_edges) >= 0.20)):
                return (
                    f"unexpected extra model/element edge contours in drawing area "
                    f"({unmatched_sub}/{len(sub_edges)} sub contour px unmatched in ref)"
                )

        # 5. Foreground-local color comparison inside the rendered model drawing area
        #    (excluding background and left legend margin): catches solid/localized color
        #    patches on the model that stay below the 2% full-canvas pixel allowance, while
        #    tolerating 3x3 edge-local antialiasing and 1px subpixel shifts.
        bg_thr = 20
        fg_total = 0
        fg_diff_pts: list[tuple[int, int]] = []
        for yy in range(edge_y0, edge_y1):
            row = yy * row_stride
            for xx in range(edge_x0, edge_x1):
                o = row + xx * 3
                ra, ga, ba = rgb_a[o], rgb_a[o + 1], rgb_a[o + 2]
                rb, gb, bb = rgb_b[o], rgb_b[o + 1], rgb_b[o + 2]
                in_fg_b = (
                    abs(rb - br_b) > bg_thr
                    or abs(gb - bg_b_g) > bg_thr
                    or abs(bb - bb_b) > bg_thr
                )
                in_fg_a = (
                    abs(ra - br_a) > bg_thr
                    or abs(ga - bg_a_g) > bg_thr
                    or abs(ba - bb_a) > bg_thr
                )
                if not (in_fg_b or in_fg_a):
                    continue
                fg_total += 1
                if abs(ra - rb) > thr or abs(ga - gb) > thr or abs(ba - bb) > thr:
                    fg_diff_pts.append((xx, yy))
        if fg_total >= 400 and len(fg_diff_pts) >= 200:
            fg_err = 0
            for xx, yy in fg_diff_pts:
                o = yy * row_stride + xx * 3
                ra, ga, ba = rgb_a[o], rgb_a[o + 1], rgb_a[o + 2]
                rb, gb, bb = rgb_b[o], rgb_b[o + 1], rgb_b[o + 2]
                y0_n = yy - 1 if yy > 0 else 0
                y1_n = yy + 1 if yy + 1 < ha else ha - 1
                x0_n = xx - 1 if xx > 0 else 0
                x1_n = xx + 1 if xx + 1 < wa else wa - 1
                br_min = bg_min = bb_min = 255
                br_max = bg_max = bb_max = 0
                ar_min = ag_min = ab_min = 255
                ar_max = ag_max = ab_max = 0
                for ny in range(y0_n, y1_n + 1):
                    nrow = ny * row_stride
                    for nx in range(x0_n, x1_n + 1):
                        no = nrow + nx * 3
                        r2, g2, b2 = rgb_b[no], rgb_b[no + 1], rgb_b[no + 2]
                        if r2 < br_min:
                            br_min = r2
                        if r2 > br_max:
                            br_max = r2
                        if g2 < bg_min:
                            bg_min = g2
                        if g2 > bg_max:
                            bg_max = g2
                        if b2 < bb_min:
                            bb_min = b2
                        if b2 > bb_max:
                            bb_max = b2
                        r1, g1, b1 = rgb_a[no], rgb_a[no + 1], rgb_a[no + 2]
                        if r1 < ar_min:
                            ar_min = r1
                        if r1 > ar_max:
                            ar_max = r1
                        if g1 < ag_min:
                            ag_min = g1
                        if g1 > ag_max:
                            ag_max = g1
                        if b1 < ab_min:
                            ab_min = b1
                        if b1 > ab_max:
                            ab_max = b1
                a_in_b = (
                    br_min - thr <= ra <= br_max + thr
                    and bg_min - thr <= ga <= bg_max + thr
                    and bb_min - thr <= ba <= bb_max + thr
                )
                if a_in_b:
                    b_in_a = (
                        ar_min - thr <= rb <= ar_max + thr
                        and ag_min - thr <= gb <= ag_max + thr
                        and ab_min - thr <= bb <= ab_max + thr
                    )
                    a_contrast = (ar_max - ar_min) >= 24 or (ag_max - ag_min) >= 24 or (ab_max - ab_min) >= 24
                    if b_in_a or a_contrast:
                        continue
                fg_err += 1
            if fg_err >= 200 and fg_err / fg_total > 0.05:
                return (
                    f"foreground model color mismatch in drawing area "
                    f"({fg_err}/{fg_total} foreground px differ, {fg_err / fg_total:.1%})"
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
        id_fmt = "%m %W %H %w %h %T\n" if suf_a == ".gif" else "%m %w %h\n"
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
                if suf_a == ".gif":
                    if len(parts) < 5:
                        return 1, f"PIXEL_FAIL: {label} unreadable geometry\n"
                    fmt0 = fmt0 or parts[0]
                    pw, ph, fw, fh = int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])
                    frame_dims.append((pw if pw > 0 else fw, ph if ph > 0 else fh))
                    delays.append(parts[5] if len(parts) > 5 else "0")
                else:
                    if len(parts) < 3:
                        return 1, f"PIXEL_FAIL: {label} unreadable geometry\n"
                    fmt0 = fmt0 or parts[0]
                    frame_dims.append((int(parts[1]), int(parts[2])))
                    delays.append("0")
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
        cmp_a, cmp_b, cmp_coder = img_a, img_b, coder
        if suf_a == ".gif":
            # Coalesce GIFs onto their logical canvas so frame offsets, disposal methods,
            # and transparency are faithfully compared as displayed playback frames.
            for src_rel, dst_name, label in (
                (img_a, "a_coal.miff", rel_a),
                (img_b, "b_coal.miff", rel_b),
            ):
                rc_c = subprocess.run(
                    ["convert", f"gif:{src_rel}", "-coalesce", f"miff:{dst_name}"],
                    check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
                )
                if rc_c.returncode != 0 or not Path(td, dst_name).is_file():
                    return 1, f"PIXEL_FAIL: {label} GIF coalesce failed\n"
            cmp_a, cmp_b, cmp_coder = "a_coal.miff", "b_coal.miff", "miff"
        worst_px, worst_frac, worst_idx = 0.0, 0.0, 0
        frame_fracs: list[tuple[int, float, float]] = []
        for idx in range(frames_a):
            fw, fh = fdims_a[idx]
            r = subprocess.run(
                ["compare", "-metric", "AE", "-fuzz", IMG_FUZZ,
                 f"{cmp_coder}:{cmp_a}[{idx}]", f"{cmp_coder}:{cmp_b}[{idx}]", "null:"],
                check=False, cwd=td, capture_output=True, text=True, timeout=60, env=env,
            )
            tok = (r.stderr or "").strip().split()
            try:
                diff_px = float(tok[0])
            except (IndexError, ValueError):
                return 1, f"PIXEL_FAIL: compare error: {(r.stderr or r.stdout).strip()[:200]}\n"
            frac = diff_px / max(1, fw * fh)
            frame_fracs.append((idx, diff_px, frac))
            if frac > worst_frac:
                worst_px, worst_frac, worst_idx = diff_px, frac, idx
    except subprocess.TimeoutExpired:
        return 1, "PIXEL_FAIL: timed out\n"
    cached_ppms: list[tuple[int, int, bytes]] | None = None
    if worst_frac > IMG_TOL:
        # Bounded edge-local 3x3 antialiasing / 1px subpixel shift residual check (handles dense
        # antialiased linework whose raw AE diff exceeds 15% without a fixed raw-diff cutoff).
        aa_worst_px, aa_worst_frac, aa_worst_idx = 0.0, 0.0, 0
        aa_ok = True
        for idx, diff_px, frac in frame_fracs:
            if frac <= IMG_TOL:
                if frac > aa_worst_frac:
                    aa_worst_px, aa_worst_frac, aa_worst_idx = diff_px, frac, idx
                continue
            pa = _decode_frame_ppm(cmp_a, cmp_coder, idx, td, env)
            pb = _decode_frame_ppm(cmp_b, cmp_coder, idx, td, env)
            if pa is None or pb is None or pa[:2] != pb[:2]:
                aa_ok = False
                break
            if frames_a == 1 and idx == 0:
                cached_ppms = [pa, pb]
            max_res = int(IMG_TOL * pa[0] * pa[1])
            res_px, res_frac = _aa_residual_diff(pa[2], pb[2], pa[0], pa[1], thr=26, max_residual=max_res)
            if res_frac > aa_worst_frac:
                aa_worst_px, aa_worst_frac, aa_worst_idx = float(res_px), res_frac, idx
            if res_frac > IMG_TOL:
                aa_ok = False
                break
        if aa_ok and aa_worst_frac <= IMG_TOL:
            worst_px, worst_frac, worst_idx = aa_worst_px, aa_worst_frac, aa_worst_idx
    if worst_frac > IMG_TOL:
        tag = f" frame {worst_idx}/{frames_a}" if frames_a > 1 else ""
        return 1, (
            f"PIXEL_DIFF: {fmt_a} {wa}x{ha}{tag} {int(worst_px)} px differ ({worst_frac:.2%}, fuzz={IMG_FUZZ}, tol={IMG_TOL:.0%})\n"
        )
    if frames_a == 1:
        ann_err = _bottom_annotation_check(cmp_a, cmp_b, cmp_coder, wa, ha, td, env, ppms=cached_ppms)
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

    for raw in _split_lines(text):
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


def _canon_int_tok(tok: str) -> str:
    """Canonicalize valid ASCII integer labels ('01' -> '1') while keeping floats/names unchanged."""
    if len(tok) <= 64 and _INT_RE.match(tok):
        return str(int(tok))
    return tok


def _abq_record_key(rec: str, hdr: str) -> tuple[str, ...]:
    fields = _abq_record_fields(rec)
    if hdr.startswith("*NODE") and fields:
        return (_canon_int_tok(fields[0]),)
    if hdr.startswith("*CLOAD") and len(fields) >= 2:
        return (_canon_int_tok(fields[0]), _canon_int_tok(fields[1]))
    if hdr.startswith("*BOUNDARY") and len(fields) >= 3:
        return (_canon_int_tok(fields[0]), _canon_int_tok(fields[1]), _canon_int_tok(fields[2]))
    if hdr == "" and len(fields) >= 2:
        return (_canon_int_tok(fields[0]), _canon_int_tok(fields[1]))
    return tuple(_canon_int_tok(f) for f in fields)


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


def _fbd_lines_match(la: str, lb: str, pnt_tols: tuple[float, float, float] | None = None) -> bool:
    if la == lb:
        return True
    ta, tb = la.split(), lb.split()
    if len(ta) != len(tb):
        return False
    head = ta[0].lower()
    is_pnt = head == "pnt"
    is_valu = head == "valu"
    for idx, (xa, xb) in enumerate(zip(ta, tb)):
        if xa == xb:
            continue
        if idx == 0 and xa.lower() == xb.lower():
            continue
        if _REAL_RE.match(xa) and _REAL_RE.match(xb):
            if is_pnt and 2 <= idx <= 4 and pnt_tols is not None:
                va, vb = _to_float(xa), _to_float(xb)
                if math.isfinite(va) and math.isfinite(vb) and abs(va - vb) <= pnt_tols[idx - 2]:
                    continue
                return False
            if (is_pnt or is_valu) and idx >= 2 or not (_INT_RE.match(xa) and _INT_RE.match(xb)):
                if _floats_close(_to_float(xa), _to_float(xb)):
                    continue
        return False
    return True


def _token_half_ulp_coord(tok: str) -> float:
    """Printed rounding half-ULP for a coordinate token (0.0 for exact integer tokens)."""
    s = tok.strip().lstrip("+-").replace("D", "E").replace("d", "e")
    if "." not in s and "e" not in s:
        return 0.0
    return _token_half_ulp(tok)


def _parse_fbd_geom(text: str):
    """Parse FBD valu/pnt coordinates, line segments, and 3/4-line surf/gsur loops."""
    valus: dict[str, float] = {}
    pnts: dict[str, tuple[float, float, float]] = {}
    pnt_ulps: dict[str, tuple[float, float, float]] = {}
    all_pts: list[tuple[float, float, float]] = []
    all_ulps: list[tuple[float, float, float]] = []
    line_defs: list[tuple[str, str, str, tuple[float, float, float], tuple[float, float, float],
                          tuple[float, float, float], tuple[float, float, float]]] = []
    line_map: dict[str, tuple[str, str]] = {}
    surf_loops: list[tuple[str, list[str], list[tuple[float, float, float]], list[tuple[float, float, float]]]] = []

    def _resolve(tok: str) -> tuple[float | None, float]:
        if _REAL_RE.match(tok):
            return _to_float(tok), _token_half_ulp_coord(tok)
        v = valus.get(tok)
        return (v, 0.0) if v is not None else (None, 0.0)

    def _chain(edges: list[tuple[str, str]]) -> list[str] | None:
        if len(edges) not in (3, 4):
            return None
        rem = list(edges)
        u0, v0 = rem.pop(0)
        chain = [u0, v0]
        while rem:
            cur = chain[-1]
            nxt = None
            for idx, (a, b) in enumerate(rem):
                if a == cur:
                    chain.append(b)
                    nxt = idx
                    break
                if b == cur:
                    chain.append(a)
                    nxt = idx
                    break
            if nxt is None:
                return None
            rem.pop(nxt)
        if chain[-1] != chain[0]:
            return None
        verts = chain[:-1]
        return verts if len(set(verts)) == len(edges) else None

    for raw in _split_lines(text):
        s = re.sub(r"\s+", " ", raw.strip())
        if not s or s.startswith("#"):
            continue
        toks = s.split(" ")
        head = toks[0].lower()
        if head == "valu" and len(toks) >= 3 and _REAL_RE.match(toks[2]):
            valus[toks[1]] = _to_float(toks[2])
        elif head == "pnt" and len(toks) >= 5:
            vx, ux = _resolve(toks[2])
            vy, uy = _resolve(toks[3])
            vz, uz = _resolve(toks[4])
            if vx is not None and vy is not None and vz is not None:
                pt = (vx, vy, vz)
                ul = (ux, uy, uz)
                pnts[toks[1]] = pt
                pnt_ulps[toks[1]] = ul
                all_pts.append(pt)
                all_ulps.append(ul)
        elif head == "line" and len(toks) >= 4:
            p1, p2 = toks[2], toks[3]
            if p1 in pnts and p2 in pnts:
                line_map[toks[1]] = (p1, p2)
                line_defs.append((toks[1], p1, p2, pnts[p1], pnts[p2], pnt_ulps[p1], pnt_ulps[p2]))
        elif head in ("surf", "gsur") and len(toks) >= 5:
            start = 4 if head == "gsur" else 2
            lrefs = [line_map[t] for t in toks[start:] if t in line_map]
            verts = _chain(lrefs)
            if verts is not None and all(v in pnts for v in verts):
                surf_loops.append((toks[1], verts, [pnts[v] for v in verts], [pnt_ulps[v] for v in verts]))
    return pnts, pnt_ulps, all_pts, all_ulps, line_defs, surf_loops


def _fbd_coord_tols(text: str) -> tuple[float, float, float] | None:
    """Compute extent-based per-axis coordinate tolerances from ref .fbd pnt records."""
    _pnts, _ulps, all_pts, all_ulps, _lines, _surfs = _parse_fbd_geom(text)
    if len(all_pts) < 2:
        return None
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    zs = [p[2] for p in all_pts]
    spans = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    bbox_span = max(spans)
    if bbox_span <= 1e-10:
        return None
    max_ulps = (
        max(u[0] for u in all_ulps),
        max(u[1] for u in all_ulps),
        max(u[2] for u in all_ulps),
    )
    return (
        max(1e-3 * spans[0], 1e-4 * bbox_span, min(5.0 * max_ulps[0], 0.05 * bbox_span), 1e-9),
        max(1e-3 * spans[1], 1e-4 * bbox_span, min(5.0 * max_ulps[1], 0.05 * bbox_span), 1e-9),
        max(1e-3 * spans[2], 1e-4 * bbox_span, min(5.0 * max_ulps[2], 0.05 * bbox_span), 1e-9),
    )


def _check_fbd_elements_geometry(text_a: str, text_b: str) -> str | None:
    """Reject collapsed FBD line segments or zero-area surface loops relative to ref."""
    pnts_a, _ua, _apa, _aua, _la, _sa = _parse_fbd_geom(text_a)
    _pnts_b, _ub, _apb, _aub, lines_b, surfs_b = _parse_fbd_geom(text_b)
    for lname, p1, p2, g1, g2, u1, u2 in lines_b:
        if p1 not in pnts_a or p2 not in pnts_a:
            continue
        c1, c2 = pnts_a[p1], pnts_a[p2]
        dx_g, dy_g, dz_g = g2[0] - g1[0], g2[1] - g1[1], g2[2] - g1[2]
        dg = math.sqrt(dx_g * dx_g + dy_g * dy_g + dz_g * dz_g)
        if dg == 0.0:
            continue
        dc = math.sqrt((c2[0] - c1[0]) ** 2 + (c2[1] - c1[1]) ** 2 + (c2[2] - c1[2]) ** 2)
        if dc == 0.0:
            return f"line '{lname}' collapsed distinct endpoints ({p1}, {p2}) to identical coordinates"
        e1 = (max(u1[0], 1e-15 * max(1.0, abs(g1[0]))), max(u1[1], 1e-15 * max(1.0, abs(g1[1]))), max(u1[2], 1e-15 * max(1.0, abs(g1[2]))))
        e2 = (max(u2[0], 1e-15 * max(1.0, abs(g2[0]))), max(u2[1], 1e-15 * max(1.0, abs(g2[1]))), max(u2[2], 1e-15 * max(1.0, abs(g2[2]))))
        edge_eps = ((e1[0] + e2[0]) * abs(dx_g) + (e1[1] + e2[1]) * abs(dy_g) + (e1[2] + e2[2]) * abs(dz_g)) / dg
        if dg > max(2.0 * edge_eps, 1e-12) and dc < 0.5 * dg:
            return f"line '{lname}' collapsed length ({dc:.6g} vs ref {dg:.6g})"
    for sname, verts, gp, gu in surfs_b:
        if not all(v in pnts_a for v in verts):
            continue
        cp = [pnts_a[v] for v in verts]
        eps = [
            (
                max(gu[i][0], 1e-15 * max(1.0, abs(gp[i][0]))),
                max(gu[i][1], 1e-15 * max(1.0, abs(gp[i][1]))),
                max(gu[i][2], 1e-15 * max(1.0, abs(gp[i][2]))),
            )
            for i in range(len(verts))
        ]
        tris = ((0, 1, 2),) if len(verts) == 3 else ((0, 1, 2), (0, 2, 3))
        ag = [0.0, 0.0, 0.0]
        ac = [0.0, 0.0, 0.0]
        a_noise = 0.0
        for i0, i1, i2 in tris:
            tg, ng = _tri_area2_and_noise(gp[i0], gp[i1], gp[i2], eps[i0], eps[i1], eps[i2])
            tc, _ = _tri_area2_and_noise(cp[i0], cp[i1], cp[i2], eps[i0], eps[i1], eps[i2])
            for k in range(3):
                ag[k] += tg[k]
                ac[k] += tc[k]
            a_noise += ng
        mag_g = math.sqrt(ag[0] ** 2 + ag[1] ** 2 + ag[2] ** 2)
        a_floor = max(a_noise, 1e-15 * max(mag_g, 1.0))
        if mag_g > 2.0 * a_floor:
            dot = ag[0] * ac[0] + ag[1] * ac[1] + ag[2] * ac[2]
            if dot <= 0.0:
                return f"surface '{sname}' flattened or reversed orientation"
            diff_mag = math.sqrt((ac[0] - ag[0]) ** 2 + (ac[1] - ag[1]) ** 2 + (ac[2] - ag[2]) ** 2)
            if diff_mag > max(0.5 * mag_g, 10.0 * a_floor):
                return f"surface '{sname}' area/normal distorted"
    return None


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
    for lineno, raw in enumerate(_split_lines(text), 1):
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
        for raw in _split_lines(text):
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
    pnt_tols = _fbd_coord_tols(text_b)

    def _line_eq(la: str, lb: str) -> bool:
        return _fbd_lines_match(la, lb, pnt_tols=pnt_tols)

    for idx, ((ka, va), (kb, vb)) in enumerate(zip(ba, bb), 1):
        if ka != kb:
            return 1, f"DIFF: block {idx} kind {ka} != {kb}\n"
        if ka == "cmd":
            if not _line_eq(str(va), str(vb)):
                return 1, f"DIFF: command block {idx}: '{va}' != '{vb}'\n"
        else:
            ok, only_a, only_b = _match_record_bags(list(va), list(vb), _fbd_line_key, _line_eq)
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
                        _line_eq(la, lb) for la, lb in zip(seq_a, seq_b)
                    ):
                        return 1, f"DIFF: repeated definition order differs for {key[0]} '{key[1]}'\n"
    if _fbd_dependency_violation(text_b) is None:
        dep_err = _fbd_dependency_violation(text_a)
        if dep_err:
            return 1, f"DIFF: fbd dependency order: {dep_err}\n"
    geom_err = _check_fbd_elements_geometry(text_a, text_b)
    if geom_err:
        return 1, f"DIFF: fbd geometry error: {geom_err}\n"
    return 0, f"MATCH: equivalent fbd records (reordered within independent blocks, {len(ba)} blocks)\n"


def _token_half_ulp(tok: str) -> float:
    s = tok.strip().lstrip("+-").replace("D", "E").replace("d", "e")
    if "e" in s:
        mant, exp_s = s.split("e", 1)
        try:
            exp = int(exp_s)
        except ValueError:
            return 0.0
    else:
        mant, exp = s, 0
    frac = len(mant.split(".", 1)[1]) if "." in mant else 0
    return 0.5 * (10.0 ** (exp - frac))


def _abq_elem_shape(etype: str) -> tuple[str, int] | None:
    et = etype.upper().strip()
    for pfx, shape in (
        ("C3D4", ("tet", 4)), ("F3D4", ("tet", 4)), ("DC3D4", ("tet", 4)),
        ("C3D10", ("tet", 4)), ("DC3D10", ("tet", 4)),
        ("C3D6", ("wedge", 6)), ("F3D6", ("wedge", 6)), ("DC3D6", ("wedge", 6)),
        ("C3D15", ("wedge", 6)), ("DC3D15", ("wedge", 6)),
        ("C3D8", ("hex", 8)), ("F3D8", ("hex", 8)), ("DC3D8", ("hex", 8)),
        ("C3D20", ("hex", 8)), ("DC3D20", ("hex", 8)),
        ("S3", ("tri", 3)), ("STRI3", ("tri", 3)), ("M3D3", ("tri", 3)),
        ("CPS3", ("tri", 3)), ("CPE3", ("tri", 3)), ("CAX3", ("tri", 3)),
        ("S6", ("tri", 3)), ("STRI65", ("tri", 3)), ("M3D6", ("tri", 3)),
        ("CPS6", ("tri", 3)), ("CPE6", ("tri", 3)), ("CAX6", ("tri", 3)),
        ("S4", ("quad", 4)), ("M3D4", ("quad", 4)), ("CPS4", ("quad", 4)),
        ("CPE4", ("quad", 4)), ("CAX4", ("quad", 4)),
        ("S8", ("quad", 4)), ("M3D8", ("quad", 4)), ("CPS8", ("quad", 4)),
        ("CPE8", ("quad", 4)), ("CAX8", ("quad", 4)),
    ):
        if et.startswith(pfx):
            return shape
    return None


def _parse_abq_nodes_elems(sections: list[tuple[str, list[str]]]):
    nodes: dict[int, tuple[float, float, float]] = {}
    node_ulps: dict[int, tuple[float, float, float]] = {}
    elems: dict[int, tuple[str, list[int]]] = {}
    for hdr, recs in sections:
        if hdr.startswith("*NODE"):
            for rec in recs:
                parts = _abq_record_fields(rec)
                if len(parts) < 2 or not _INT_RE.match(parts[0]):
                    continue
                nid = int(parts[0])
                coords = [0.0, 0.0, 0.0]
                ulps = [0.0, 0.0, 0.0]
                ok = True
                for k in range(3):
                    if k + 1 < len(parts) and parts[k + 1]:
                        if not _REAL_RE.match(parts[k + 1]):
                            ok = False
                            break
                        coords[k] = _to_float(parts[k + 1])
                        ulps[k] = _token_half_ulp_coord(parts[k + 1])
                if ok:
                    nodes[nid] = (coords[0], coords[1], coords[2])
                    node_ulps[nid] = (ulps[0], ulps[1], ulps[2])
        elif hdr.startswith("*ELEMENT"):
            m = re.search(r"\bTYPE\s*=\s*([A-Z0-9_]+)", hdr)
            if not m:
                continue
            sh = _abq_elem_shape(m.group(1))
            if sh is None:
                continue
            kind, ncorners = sh
            for rec in recs:
                parts = [p for p in _abq_record_fields(rec) if p]
                if len(parts) < 1 + ncorners or not all(_INT_RE.match(p) for p in parts):
                    continue
                elems[int(parts[0])] = (kind, [int(p) for p in parts[1:]])
    return nodes, node_ulps, elems


def _tet_vol6_and_noise(p0, p1, p2, p3, e0, e1, e2, e3):
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx, cy, cz = p3[0] - p0[0], p3[1] - p0[1], p3[2] - p0[2]
    mx = by * cz - bz * cy
    my = bz * cx - bx * cz
    mz = bx * cy - by * cx
    vol6 = ax * mx + ay * my + az * mz
    nx_ = cy * az - cz * ay
    ny_ = cz * ax - cx * az
    nz_ = cx * ay - cy * ax
    kx_ = ay * bz - az * by
    ky_ = az * bx - ax * bz
    kz_ = ax * by - ay * bx
    eax, eay, eaz = e1[0] + e0[0], e1[1] + e0[1], e1[2] + e0[2]
    ebx, eby, ebz = e2[0] + e0[0], e2[1] + e0[1], e2[2] + e0[2]
    ecx, ecy, ecz = e3[0] + e0[0], e3[1] + e0[1], e3[2] + e0[2]
    noise = (
        abs(mx) * eax + abs(my) * eay + abs(mz) * eaz
        + abs(nx_) * ebx + abs(ny_) * eby + abs(nz_) * ebz
        + abs(kx_) * ecx + abs(ky_) * ecy + abs(kz_) * ecz
    )
    return vol6, noise


def _tri_area2_and_noise(p0, p1, p2, e0, e1, e2):
    ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = ay * bz - az * by
    cy = az * bx - ax * bz
    cz = ax * by - ay * bx
    eax, eay, eaz = e1[0] + e0[0], e1[1] + e0[1], e1[2] + e0[2]
    ebx, eby, ebz = e2[0] + e0[0], e2[1] + e0[1], e2[2] + e0[2]
    nx_err = abs(bz) * eay + abs(by) * eaz + abs(az) * eby + abs(ay) * ebz
    ny_err = abs(bx) * eaz + abs(bz) * eax + abs(ax) * ebz + abs(az) * ebx
    nz_err = abs(by) * eax + abs(bx) * eay + abs(ay) * ebx + abs(ax) * eby
    noise = math.sqrt(nx_err * nx_err + ny_err * ny_err + nz_err * nz_err)
    return (cx, cy, cz), noise


_SOLID_DECOMP = {
    "tet": ((0, 1, 2, 3),),
    "wedge": ((0, 1, 2, 3), (1, 2, 3, 4), (2, 3, 4, 5)),
    "hex": ((0, 1, 3, 4), (1, 2, 3, 6), (1, 4, 5, 6), (3, 4, 6, 7), (1, 3, 4, 6)),
}
_SOLID_CORNER_TETS = {
    "hex": (
        (0, 1, 3, 4), (1, 2, 0, 5), (2, 3, 1, 6), (3, 0, 2, 7),
        (4, 7, 5, 0), (5, 4, 6, 1), (6, 5, 7, 2), (7, 6, 4, 3),
    ),
    "wedge": (
        (0, 1, 2, 3), (1, 2, 0, 4), (2, 0, 1, 5),
        (3, 5, 4, 0), (4, 3, 5, 1), (5, 4, 3, 2),
    ),
}
_SURF_DECOMP = {
    "tri": ((0, 1, 2),),
    "quad": ((0, 1, 2), (0, 2, 3)),
}
_QUAD_CORNER_TRIS = ((3, 0, 1), (0, 1, 2), (1, 2, 3), (2, 3, 0))
_QUAD_EDGE_MIDNODES = {
    ("tri", 6): ((0, 1, 3), (1, 2, 4), (2, 0, 5)),
    ("quad", 8): ((0, 1, 4), (1, 2, 5), (2, 3, 6), (3, 0, 7)),
    ("tet", 10): ((0, 1, 4), (1, 2, 5), (2, 0, 6), (0, 3, 7), (1, 3, 8), (2, 3, 9)),
    ("wedge", 15): (
        (0, 1, 6), (1, 2, 7), (2, 0, 8),
        (3, 4, 9), (4, 5, 10), (5, 3, 11),
        (0, 3, 12), (1, 4, 13), (2, 5, 14),
    ),
    ("hex", 20): (
        (0, 1, 8), (1, 2, 9), (2, 3, 10), (3, 0, 11),
        (4, 5, 12), (5, 6, 13), (6, 7, 14), (7, 4, 15),
        (0, 4, 16), (1, 5, 17), (2, 6, 18), (3, 7, 19),
    ),
}
_CORNER_COUNTS = {"tet": 4, "wedge": 6, "hex": 8, "tri": 3, "quad": 4}
_S8_SAMPLE_PTS = (
    (0.0, 0.0),
    (0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0),
    (-0.5773502691896257, -0.5773502691896257),
    (0.5773502691896257, -0.5773502691896257),
    (0.5773502691896257, 0.5773502691896257),
    (-0.5773502691896257, 0.5773502691896257),
)
_S6_SAMPLE_PTS = (
    (1.0 / 3.0, 1.0 / 3.0),
    (0.5, 0.0), (0.5, 0.5), (0.0, 0.5),
    (1.0 / 6.0, 1.0 / 6.0), (2.0 / 3.0, 1.0 / 6.0), (1.0 / 6.0, 2.0 / 3.0),
)


def _quad2d_shape_derivs(kind: str, xi: float, eta: float):
    if kind == "quad":
        dxi = (
            0.25 * (1.0 - eta) * (2.0 * xi + eta),
            0.25 * (1.0 - eta) * (2.0 * xi - eta),
            0.25 * (1.0 + eta) * (2.0 * xi + eta),
            0.25 * (1.0 + eta) * (2.0 * xi - eta),
            -xi * (1.0 - eta),
            0.5 * (1.0 - eta * eta),
            -xi * (1.0 + eta),
            -0.5 * (1.0 - eta * eta),
        )
        deta = (
            0.25 * (1.0 - xi) * (xi + 2.0 * eta),
            0.25 * (1.0 + xi) * (-xi + 2.0 * eta),
            0.25 * (1.0 + xi) * (xi + 2.0 * eta),
            0.25 * (1.0 - xi) * (-xi + 2.0 * eta),
            -0.5 * (1.0 - xi * xi),
            -eta * (1.0 + xi),
            0.5 * (1.0 - xi * xi),
            -eta * (1.0 - xi),
        )
        return dxi, deta
    zeta = 1.0 - xi - eta
    dxi = (1.0 - 4.0 * zeta, 4.0 * xi - 1.0, 0.0, 4.0 * (zeta - xi), 4.0 * eta, -4.0 * eta)
    deta = (1.0 - 4.0 * zeta, 0.0, 4.0 * eta - 1.0, -4.0 * xi, 4.0 * xi, 4.0 * (zeta - eta))
    return dxi, deta


def _quad2d_jacobian_and_noise(kind: str, pts, xi: float, eta: float, ex: float, ey: float, ez: float):
    dxi, deta = _quad2d_shape_derivs(kind, xi, eta)
    ux = uy = uz = vx = vy = vz = 0.0
    s_dxi = s_deta = 0.0
    for a, b, p in zip(dxi, deta, pts):
        ux += a * p[0]
        uy += a * p[1]
        uz += a * p[2]
        vx += b * p[0]
        vy += b * p[1]
        vz += b * p[2]
        s_dxi += abs(a)
        s_deta += abs(b)
    jx = uy * vz - uz * vy
    jy = uz * vx - ux * vz
    jz = ux * vy - uy * vx
    dux, duy, duz = s_dxi * ex, s_dxi * ey, s_dxi * ez
    dvx, dvy, dvz = s_deta * ex, s_deta * ey, s_deta * ez
    djx = abs(uy) * dvz + abs(uz) * dvy + abs(vy) * duz + abs(vz) * duy
    djy = abs(uz) * dvx + abs(ux) * dvz + abs(vz) * dux + abs(vx) * duz
    djz = abs(ux) * dvy + abs(uy) * dvx + abs(vx) * duy + abs(vy) * dux
    return (jx, jy, jz), math.sqrt(djx * djx + djy * djy + djz * djz)


def _check_abq_elements_geometry(sa: list[tuple[str, list[str]]], sb: list[tuple[str, list[str]]]) -> str | None:
    """Validate Abaqus *NODE/*ELEMENT geometry against ref: reject collapsed edges/vertices,
    zero-thickness solid collapse, and inverted solid/surface element orientation."""
    na, _, ea = _parse_abq_nodes_elems(sa)
    nb, ulps_b, eb = _parse_abq_nodes_elems(sb)
    if not nb or not eb:
        return None
    for eid, (kind, all_conn) in eb.items():
        if eid not in ea:
            continue
        nc = _CORNER_COUNTS.get(kind, len(all_conn))
        if len(all_conn) < nc:
            continue
        conn = all_conn[:nc]
        if any(n not in nb or n not in na for n in conn):
            continue
        pg = [nb[n] for n in conn]
        pc = [na[n] for n in conn]
        eps = [
            (
                max(ulps_b[n][0], 1e-15 * max(1.0, abs(nb[n][0]))),
                max(ulps_b[n][1], 1e-15 * max(1.0, abs(nb[n][1]))),
                max(ulps_b[n][2], 1e-15 * max(1.0, abs(nb[n][2]))),
            )
            for n in conn
        ]
        nv = len(conn)
        for i in range(nv):
            for j in range(i + 1, nv):
                dx_g, dy_g, dz_g = pg[j][0] - pg[i][0], pg[j][1] - pg[i][1], pg[j][2] - pg[i][2]
                dg = math.sqrt(dx_g * dx_g + dy_g * dy_g + dz_g * dz_g)
                if dg == 0.0:
                    continue
                dx_c, dy_c, dz_c = pc[j][0] - pc[i][0], pc[j][1] - pc[i][1], pc[j][2] - pc[i][2]
                dc = math.sqrt(dx_c * dx_c + dy_c * dy_c + dz_c * dz_c)
                if dc == 0.0:
                    return f"element {eid} collapsed distinct vertices ({conn[i]}, {conn[j]}) to identical coordinates"
                edge_eps = (
                    (eps[i][0] + eps[j][0]) * abs(dx_g)
                    + (eps[i][1] + eps[j][1]) * abs(dy_g)
                    + (eps[i][2] + eps[j][2]) * abs(dz_g)
                ) / dg
                if dg > max(2.0 * edge_eps, 1e-12) and dc <= 0.1 * dg:
                    return f"element {eid} collapsed edge ({conn[i]}, {conn[j]}): {dc:.6g} vs ref {dg:.6g}"
        tets = _SOLID_DECOMP.get(kind)
        if tets:
            vg = 0.0
            vc = 0.0
            v_noise = 0.0
            for a_, b_, c_, d_ in tets:
                tg, ng = _tet_vol6_and_noise(pg[a_], pg[b_], pg[c_], pg[d_], eps[a_], eps[b_], eps[c_], eps[d_])
                tc, _ = _tet_vol6_and_noise(pc[a_], pc[b_], pc[c_], pc[d_], eps[a_], eps[b_], eps[c_], eps[d_])
                vg += tg
                vc += tc
                v_noise += ng
            v_floor = max(v_noise, 1e-15 * max(abs(vg), 1.0))
            if abs(vg) > 2.0 * v_floor:
                if vc * vg <= 0.0:
                    return f"element {eid} collapsed or inverted signed volume ({vc / 6.0:.6g} vs ref {vg / 6.0:.6g})"
                if abs(vc) < 0.5 * abs(vg):
                    return f"element {eid} collapsed signed volume ({vc / 6.0:.6g} vs ref {vg / 6.0:.6g})"
            for a_, b_, c_, d_ in _SOLID_CORNER_TETS.get(kind, ()):
                tg, ng = _tet_vol6_and_noise(pg[a_], pg[b_], pg[c_], pg[d_], eps[a_], eps[b_], eps[c_], eps[d_])
                tc, _ = _tet_vol6_and_noise(pc[a_], pc[b_], pc[c_], pc[d_], eps[a_], eps[b_], eps[c_], eps[d_])
                c_floor = max(ng, 1e-15 * max(abs(tg), 1.0))
                if abs(tg) > 2.0 * c_floor and tc * tg <= 0.0:
                    return f"element {eid} local corner Jacobian collapsed or inverted"
        tris = _SURF_DECOMP.get(kind)
        if tris:
            ag = [0.0, 0.0, 0.0]
            ac = [0.0, 0.0, 0.0]
            a_noise = 0.0
            for a_, b_, c_ in tris:
                tg, ng = _tri_area2_and_noise(pg[a_], pg[b_], pg[c_], eps[a_], eps[b_], eps[c_])
                tc, _ = _tri_area2_and_noise(pc[a_], pc[b_], pc[c_], eps[a_], eps[b_], eps[c_])
                for k in range(3):
                    ag[k] += tg[k]
                    ac[k] += tc[k]
                a_noise += ng
            mag_g = math.sqrt(ag[0] * ag[0] + ag[1] * ag[1] + ag[2] * ag[2])
            a_floor = max(a_noise, 1e-15 * max(mag_g, 1.0))
            if mag_g > 2.0 * a_floor:
                dot = ag[0] * ac[0] + ag[1] * ac[1] + ag[2] * ac[2]
                if dot <= 0.0:
                    return f"surface element {eid} flattened or reversed normal orientation"
                diff_mag = math.sqrt((ac[0] - ag[0]) ** 2 + (ac[1] - ag[1]) ** 2 + (ac[2] - ag[2]) ** 2)
                if diff_mag > max(0.5 * mag_g, 10.0 * a_floor):
                    return f"surface element {eid} area/normal distorted"
            if kind == "quad":
                for a_, b_, c_ in _QUAD_CORNER_TRIS:
                    tg, ng = _tri_area2_and_noise(pg[a_], pg[b_], pg[c_], eps[a_], eps[b_], eps[c_])
                    tc, _ = _tri_area2_and_noise(pc[a_], pc[b_], pc[c_], eps[a_], eps[b_], eps[c_])
                    cmag_g = math.sqrt(tg[0] * tg[0] + tg[1] * tg[1] + tg[2] * tg[2])
                    if cmag_g > max(2.0 * ng, 1e-15 * max(cmag_g, 1.0)):
                        if tg[0] * tc[0] + tg[1] * tc[1] + tg[2] * tc[2] <= 0.0:
                            return f"surface element {eid} local quad corner folded or reversed"
        qedges = _QUAD_EDGE_MIDNODES.get((kind, len(all_conn)))
        if qedges:
            if all(n in nb and n in na for n in all_conn):
                pg_all = [nb[n] for n in all_conn]
                pc_all = [na[n] for n in all_conn]
                aex = max((max(ulps_b[n][0], 1e-15 * max(1.0, abs(nb[n][0]))) for n in all_conn), default=0.0)
                aey = max((max(ulps_b[n][1], 1e-15 * max(1.0, abs(nb[n][1]))) for n in all_conn), default=0.0)
                aez = max((max(ulps_b[n][2], 1e-15 * max(1.0, abs(nb[n][2]))) for n in all_conn), default=0.0)
                n_all = len(all_conn)
                for i in range(n_all):
                    for j in range(max(i + 1, nc), n_all):
                        dx_g = pg_all[j][0] - pg_all[i][0]
                        dy_g = pg_all[j][1] - pg_all[i][1]
                        dz_g = pg_all[j][2] - pg_all[i][2]
                        dg = math.sqrt(dx_g * dx_g + dy_g * dy_g + dz_g * dz_g)
                        if dg == 0.0:
                            continue
                        dc = math.sqrt(
                            (pc_all[j][0] - pc_all[i][0]) ** 2
                            + (pc_all[j][1] - pc_all[i][1]) ** 2
                            + (pc_all[j][2] - pc_all[i][2]) ** 2
                        )
                        if dc == 0.0:
                            return f"element {eid} quadratic nodes ({all_conn[i]}, {all_conn[j]}) collapsed to identical coordinates"
                        peps = 2.0 * (aex * abs(dx_g) + aey * abs(dy_g) + aez * abs(dz_g)) / dg
                        if dg > max(2.0 * peps, 1e-12) and dc < 0.25 * dg:
                            return f"element {eid} quadratic nodes ({all_conn[i]}, {all_conn[j]}) collapsed"
                if (kind == "quad" and len(all_conn) == 8) or (kind == "tri" and len(all_conn) == 6):
                    spts = _S8_SAMPLE_PTS if kind == "quad" else _S6_SAMPLE_PTS
                    for xi, eta in spts:
                        jg, jerr = _quad2d_jacobian_and_noise(kind, pg_all, xi, eta, aex, aey, aez)
                        jc, _ = _quad2d_jacobian_and_noise(kind, pc_all, xi, eta, aex, aey, aez)
                        jmag_g = math.sqrt(jg[0] ** 2 + jg[1] ** 2 + jg[2] ** 2)
                        if jmag_g > max(jerr, 1e-15 * max(jmag_g, 1.0)):
                            if jg[0] * jc[0] + jg[1] * jc[1] + jg[2] * jc[2] <= 0.0:
                                return f"element {eid} quadratic isoparametric Jacobian collapsed or inverted at ({xi:.3g}, {eta:.3g})"
            for i0, i1, im in qedges:
                n0, n1, nm = all_conn[i0], all_conn[i1], all_conn[im]
                if any(n not in nb or n not in na for n in (n0, n1, nm)):
                    continue
                g0, g1, gm = nb[n0], nb[n1], nb[nm]
                c0, c1, cm = na[n0], na[n1], na[nm]
                dgx, dgy, dgz = g1[0] - g0[0], g1[1] - g0[1], g1[2] - g0[2]
                lg2 = dgx * dgx + dgy * dgy + dgz * dgz
                if lg2 == 0.0:
                    continue
                d_m0_g = math.sqrt((gm[0] - g0[0]) ** 2 + (gm[1] - g0[1]) ** 2 + (gm[2] - g0[2]) ** 2)
                d_m1_g = math.sqrt((gm[0] - g1[0]) ** 2 + (gm[1] - g1[1]) ** 2 + (gm[2] - g1[2]) ** 2)
                d_m0_c = math.sqrt((cm[0] - c0[0]) ** 2 + (cm[1] - c0[1]) ** 2 + (cm[2] - c0[2]) ** 2)
                d_m1_c = math.sqrt((cm[0] - c1[0]) ** 2 + (cm[1] - c1[1]) ** 2 + (cm[2] - c1[2]) ** 2)
                if (d_m0_g > 0.0 and d_m0_c == 0.0) or (d_m1_g > 0.0 and d_m1_c == 0.0):
                    return f"element {eid} quadratic midside node {nm} collapsed onto endpoint"
                dcx, dcy, dcz = c1[0] - c0[0], c1[1] - c0[1], c1[2] - c0[2]
                lc2 = dcx * dcx + dcy * dcy + dcz * dcz
                if lc2 == 0.0:
                    return f"element {eid} quadratic edge ({n0}, {n1}) collapsed"
                tg_r = ((gm[0] - g0[0]) * dgx + (gm[1] - g0[1]) * dgy + (gm[2] - g0[2]) * dgz) / lg2
                tc_r = ((cm[0] - c0[0]) * dcx + (cm[1] - c0[1]) * dcy + (cm[2] - c0[2]) * dcz) / lc2
                if 0.25001 < tg_r < 0.74999 and (tc_r <= 0.25 or tc_r >= 0.75):
                    return f"element {eid} quadratic edge ({n0}, {n1}, {nm}) folded or singular"
    return None


def _node_coord_tols(sections: list[tuple[str, list[str]]]) -> tuple[float, float, float] | None:
    """Compute extent-based per-axis coordinate tolerances from ref *NODE records."""
    nodes, ulps, _ = _parse_abq_nodes_elems(sections)
    if not nodes:
        return None
    xs = [p[0] for p in nodes.values()]
    ys = [p[1] for p in nodes.values()]
    zs = [p[2] for p in nodes.values()]
    spans = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    bbox_span = max(spans)
    max_ulps = (
        max(u[0] for u in ulps.values()),
        max(u[1] for u in ulps.values()),
        max(u[2] for u in ulps.values()),
    )
    ulp_cap = 0.05 * bbox_span if bbox_span > 1e-10 else float("inf")
    return (
        max(1e-5 * spans[0], 1e-6 * bbox_span, min(5.0 * max_ulps[0], ulp_cap), 1e-9),
        max(1e-5 * spans[1], 1e-6 * bbox_span, min(5.0 * max_ulps[1], ulp_cap), 1e-9),
        max(1e-5 * spans[2], 1e-6 * bbox_span, min(5.0 * max_ulps[2], ulp_cap), 1e-9),
    )


def _abq_node_records_match(rec_a: str, rec_b: str, coord_tols: tuple[float, float, float]) -> bool:
    fa, fb = _abq_record_fields(rec_a), _abq_record_fields(rec_b)
    if len(fa) != len(fb):
        return False
    for idx, (xa, xb) in enumerate(zip(fa, fb)):
        if idx == 0:
            if not _abq_field_pair_ok(xa, xb, False):
                return False
            continue
        if xa == xb:
            continue
        if _REAL_RE.match(xa) and _REAL_RE.match(xb):
            va, vb = _to_float(xa), _to_float(xb)
            if not (math.isfinite(va) and math.isfinite(vb)):
                return False
            tol = coord_tols[idx - 1] if 1 <= idx <= 3 else _FLOAT_ATOL
            if abs(va - vb) <= tol:
                continue
        return False
    return True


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
    if not data_a.strip() or not data_b.strip():
        return 1, f"DIFF: empty file ({rel_a} {len(data_a)}B, {rel_b} {len(data_b)}B)\n"
    text_a = data_a.decode("latin-1")
    text_b = data_b.decode("latin-1")
    if _has_invalid_ctrl_delim(text_a):
        return 1, f"DIFF: {rel_a} contains invalid control record delimiter\n"
    if _has_invalid_ctrl_delim(text_b):
        return 1, f"DIFF: {rel_b} contains invalid control record delimiter\n"
    suf_a, suf_b = Path(rel_a).suffix.lower(), Path(rel_b).suffix.lower()
    if suf_a in (".fbd", ".fbb") or suf_b in (".fbd", ".fbb"):
        has_a = any(ln.strip() and not ln.strip().startswith("#") for ln in _split_lines(text_a))
        has_b = any(ln.strip() and not ln.strip().startswith("#") for ln in _split_lines(text_b))
        if not has_a or not has_b:
            return 1, "DIFF: empty or comment-only fbd file (0 records)\n"
        if data_a == data_b:
            return 0, f"MATCH: identical ({len(_split_lines(text_a))} lines, {len(data_a)} bytes)\n"
        return _compare_fbd(text_a, text_b)
    sa, sb = _abq_sections(text_a), _abq_sections(text_b)
    nrec_a = sum(len(r) for _, r in sa)
    nrec_b = sum(len(r) for _, r in sb)
    if not sa or not sb or nrec_a == 0 or nrec_b == 0:
        return 1, f"DIFF: empty or comment-only mesh/BC file (sub={nrec_a} records, ref={nrec_b} records)\n"
    if (suf_a == ".msh" or suf_b == ".msh") and not any(h.startswith("*NODE") and r for h, r in sa):
        return 1, f"DIFF: {rel_a} has no *NODE records\n"
    if data_a == data_b:
        return 0, f"MATCH: identical ({len(_split_lines(text_a))} lines, {len(data_a)} bytes)\n"
    if [h for h, _ in sa] != [h for h, _ in sb]:
        return 1, f"DIFF: section headers differ: {[h for h, _ in sa][:5]} vs {[h for h, _ in sb][:5]}\n"
    coord_tols = _node_coord_tols(sb)
    total_recs = 0
    for (hdr, ra), (_, rb) in zip(sa, sb):
        total_recs += len(rb)
        if _is_set_header(hdr):
            ca = Counter(_canon_int_tok(x) for x in ra)
            cb = Counter(_canon_int_tok(x) for x in rb)
            if ca != cb:
                only_a = list((ca - cb).elements())[:5]
                only_b = list((cb - ca).elements())[:5]
                return 1, (f"DIFF: set {hdr} differs "
                           f"(sub={len(ra)} ids, ref={len(rb)} ids); sub_only={only_a} ref_only={only_b}\n")
            continue
        if hdr.startswith("*NODE") and coord_tols is not None:
            def _node_eq(x: str, y: str, ct: tuple[float, float, float] = coord_tols) -> bool:
                return _abq_node_records_match(x, y, ct)
            eq_fn = _node_eq
        else:
            def _rec_eq(x: str, y: str, h: str = hdr) -> bool:
                return _abq_records_match(x, y, h)
            eq_fn = _rec_eq
        ok, only_a, only_b = _match_record_bags(
            ra, rb, lambda r, h=hdr: _abq_record_key(r, h), eq_fn,
        )
        if not ok:
            return 1, (f"DIFF: section {hdr or '(top)'} differs "
                       f"(sub={len(ra)} recs, ref={len(rb)} recs); sub_only={only_a} ref_only={only_b}\n")
    geom_err = _check_abq_elements_geometry(sa, sb)
    if geom_err:
        return 1, f"DIFF: mesh geometry error: {geom_err}\n"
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
