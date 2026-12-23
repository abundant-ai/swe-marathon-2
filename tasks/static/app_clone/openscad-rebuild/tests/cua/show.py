#!/usr/bin/env python3
"""/cua/bin/show: prints what the two programs show or wrote, side by side, for the CUA judge.

The judge reads the output of this tool only (cua-verify --judge-bash-output), never of free-form
shell, so a comparison's result comes from this code and not from text the explorer typed. Every
subcommand prints the submission's side, the reference's side and a RESULT line.

  show titles                 titles and sizes of each program's visible windows
  show clip [LINES]           clipboard text of each program, and their differences (timing,
                              cache and backup lines left out; folders as {WORK}, {HOME})
  show clip-raw [LINES]       exact clipboard text of each program (preserves final newline and
                              whitespace; no console-noise filtering; use for editor text)
  show clip-tail [LINES]      like clip, showing the last LINES lines of each clipboard
  show file PATH [LINES]      a file each program wrote: size, type, first lines, decoded PNG
                              pixel comparison for .png, mesh validation for .stl/.off/.obj
  show png PATH               decode both PNGs, verify format/dimensions, compare pixels tolerantly
  show ls [PATH]              the files in each program's working folder (or a subfolder)
  show pdf PATH               page count and page size of a PDF from each program
  show zip PATH MEMBER [LINES]  first lines of one member of a zip (3MF) from each program
  show grep TEXT PATH         lines containing TEXT in a file from each program
  show conf [TEXT]            each program's settings file (lines containing TEXT)
  show procs                  how many processes of each program are running

PATH is relative to the working folders /cua/sub and /cua/ref. Submission-side enumeration and
reads run under UID 10001 and resolve every path component via dir_fd + O_NOFOLLOW relative to
a trusted directory descriptor, completely separate from reference-side reads.
"""
from __future__ import annotations

import difflib
import errno
import hashlib
import io
import json
import math
import os
import pickle
import re
import stat
import struct
import subprocess
import sys
import zipfile

SIDES = (("SUBMISSION", "/cua/sub", "/cua/home-sub", ":2"), ("REFERENCE", "/cua/ref", "/cua/home-ref", ":3"))
SUB_UID = int(os.environ.get("OPENSCAD_SUB_UID", "10001"))
XAUTH = "/cua/x/root.xauth"
MAX_READ = 4 << 20
MAX_BINARY_READ = 64 << 20
MAX_HASH = 1 << 30
CONF = ".config/OpenSCAD/OpenSCAD.conf"
PNG_SIG = b"\x89PNG\r\n\x1a\n"
# Console lines that report an implementation's timings, caches and backup files. The scripted GUI
# sessions leave them out of console text (gui_grade.py, CONSOLE_NOISE); `clip` does the same.
NOISE = re.compile(r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
                   r"|CGAL Polyhedrons in cache|CGAL cache size|Saved backup file)")
PLACES = (("/cua/home-sub", "{HOME}"), ("/cua/home-ref", "{HOME}"), ("/cua/sub", "{WORK}"), ("/cua/ref", "{WORK}"))


def as_compared(text: str) -> tuple[str, int]:
    """Clipboard text as `clip` compares it: without timing, cache and backup lines, and with each
    program's own folders written as {WORK} and {HOME}. Also the number of lines left out."""
    for path, name in PLACES:
        text = text.replace(path, name)
    rows = text.splitlines()
    kept = [r for r in rows if not NOISE.match(r)]
    return "\n".join(kept), len(rows) - len(kept)


def _run_as_submission(fn, *args):
    """Run fn(*args) in a forked child dropped to SUB_UID when running as root."""
    if os.geteuid() != 0 or SUB_UID <= 0:
        return fn(*args)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            os.setgroups([])
            os.setgid(SUB_UID)
            os.setuid(SUB_UID)
            payload = (True, fn(*args))
        except BaseException as e:  # noqa: BLE001
            payload = (False, f"{type(e).__name__}: {e}")
        with os.fdopen(w, "wb") as f:
            f.write(pickle.dumps(payload))
        os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        buf = f.read()
    os.waitpid(pid, 0)
    if not buf:
        raise OSError("confined submission reader terminated unexpectedly")
    ok, val = pickle.loads(buf)
    if not ok:
        raise OSError(val)
    return val


def _split_safe_rel(rel: str, *, allow_root: bool = False) -> tuple[list[str] | None, str]:
    """Split a relative path into safe single components; reject absolute paths, NULs, and '..'."""
    if "\0" in rel or os.path.isabs(rel) or rel.startswith("/"):
        return None, "path must be relative and stay inside the working folder"
    parts: list[str] = []
    for comp in rel.split("/"):
        if comp in ("", "."):
            continue
        if comp == "..":
            return None, "path must be relative and stay inside the working folder"
        parts.append(comp)
    if not parts and not allow_root:
        return None, "path must name a file inside the working folder"
    return parts, ""


def _open_dir_confined(root: str, parts: list[str]) -> tuple[int | None, str]:
    """Walk root/parts one component at a time using dir_fd + O_NOFOLLOW + O_DIRECTORY."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        cur_fd = os.open(root, dir_flags)
    except OSError as e:
        if e.errno == errno.ELOOP:
            return None, "not shown: root goes through a link"
        if e.errno == errno.ENOENT:
            return None, "missing"
        return None, f"cannot open folder: {e.strerror}"
    for comp in parts:
        try:
            next_fd = os.open(comp, dir_flags, dir_fd=cur_fd)
        except OSError as e:
            is_link = e.errno == errno.ELOOP
            if not is_link and e.errno == errno.ENOTDIR:
                try:
                    is_link = stat.S_ISLNK(os.lstat(comp, dir_fd=cur_fd).st_mode)
                except OSError:
                    pass
            os.close(cur_fd)
            if is_link:
                return None, "not shown: the path goes through a link"
            if e.errno == errno.ENOENT:
                return None, "missing"
            if e.errno == errno.ENOTDIR:
                return None, "not a directory"
            return None, f"cannot open folder: {e.strerror}"
        os.close(cur_fd)
        cur_fd = next_fd
    return cur_fd, ""


def _read_confined(root: str, rel: str, limit: int = MAX_READ) -> tuple[bytes | None, str, str | None]:
    """Read root/rel using dir_fd + O_NOFOLLOW at every component; regular files only."""
    parts, err = _split_safe_rel(rel, allow_root=False)
    if parts is None:
        return None, err, None
    dir_fd, err = _open_dir_confined(root, parts[:-1])
    if dir_fd is None:
        return None, err, None
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError as e:
        if e.errno == errno.ELOOP:
            return None, "not shown: the path goes through a link", None
        if e.errno == errno.ENOENT:
            return None, "missing", None
        return None, f"cannot open: {e.strerror}", None
    finally:
        os.close(dir_fd)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file", None
        h, first, seen = hashlib.sha256(), b"", 0
        while seen < MAX_HASH:
            block = f.read(1 << 20)
            if not block:
                break
            h.update(block)
            if len(first) < limit:
                first += block[: limit - len(first)]
            seen += len(block)
        return first, f"{st.st_size} bytes", h.hexdigest()


def _list_confined(root: str, rel: str) -> tuple[list[tuple[str, str, int]] | None, str]:
    """Enumerate root/rel using dir_fd + O_NOFOLLOW at every component and lstat(dir_fd=...)."""
    parts, err = _split_safe_rel(rel, allow_root=True)
    if parts is None:
        return None, err
    dir_fd, err = _open_dir_confined(root, parts)
    if dir_fd is None:
        return None, err
    try:
        entries = sorted(os.listdir(dir_fd))
        rows: list[tuple[str, str, int]] = []
        for entry in entries:
            try:
                st = os.lstat(entry, dir_fd=dir_fd)
            except OSError:
                continue
            kind = ("dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode)
                    else "file" if stat.S_ISREG(st.st_mode) else "other")
            rows.append((entry, kind, st.st_size if kind == "file" else 0))
        return rows, ""
    finally:
        os.close(dir_fd)


def read_submission(root: str, rel: str, limit: int = MAX_READ) -> tuple[bytes | None, str, str | None]:
    """Read a submission file confined under SUB_UID and dir_fd + O_NOFOLLOW."""
    try:
        return _run_as_submission(_read_confined, root, rel, limit)
    except OSError as e:
        return None, f"cannot open: {e}", None


def read_reference(root: str, rel: str, limit: int = MAX_READ) -> tuple[bytes | None, str, str | None]:
    """Read a reference file via dir_fd + O_NOFOLLOW, completely separate from submission reads."""
    return _read_confined(root, rel, limit)


def list_submission(root: str, rel: str) -> tuple[list[tuple[str, str, int]] | None, str]:
    """Enumerate a submission directory confined under SUB_UID and dir_fd + O_NOFOLLOW."""
    try:
        return _run_as_submission(_list_confined, root, rel)
    except OSError as e:
        return None, f"cannot list: {e}"


def list_reference(root: str, rel: str) -> tuple[list[tuple[str, str, int]] | None, str]:
    """Enumerate a reference directory via dir_fd + O_NOFOLLOW, separate from submission reads."""
    return _list_confined(root, rel)


def read_side(side: str, root: str, rel: str, limit: int = MAX_READ) -> tuple[bytes | None, str, str | None]:
    if side == "SUBMISSION":
        return read_submission(root, rel, limit)
    return read_reference(root, rel, limit)


def list_side(side: str, root: str, rel: str) -> tuple[list[tuple[str, str, int]] | None, str]:
    if side == "SUBMISSION":
        return list_submission(root, rel)
    return list_reference(root, rel)


# Backwards-compatible alias used in unit tests and helpers.
read_inside = read_submission


def text_of(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def run_checked(cmd: list[str], display: str | None = None, timeout: float = 8) -> tuple[bool, str, str]:
    """Run a helper command and report (ok, stdout, error_detail)."""
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
    if display:
        env.update(DISPLAY=display, XAUTHORITY=XAUTH)
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return False, "", "timeout"
    except OSError as e:
        return False, "", f"exec error: {e}"
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace").strip()
    if p.returncode != 0:
        return False, out, f"exit {p.returncode}" + (f": {err[:160]}" if err else "")
    return True, out, ""


def run(cmd: list[str], display: str | None = None, timeout: float = 8) -> str:
    ok, out, _err = run_checked(cmd, display=display, timeout=timeout)
    return out if ok else ""


def head(text: str, lines: int, width: int = 200) -> str:
    rows = text.splitlines()
    out = [r[:width] for r in rows[:lines]]
    if len(rows) > lines:
        out.append(f"... ({len(rows) - lines} more lines)")
    return "\n".join(out) if out else "(empty)"


def tail(text: str, lines: int, width: int = 200) -> str:
    rows = text.splitlines()
    if len(rows) > lines:
        out = [f"... ({len(rows) - lines} earlier lines omitted)"] + [r[:width] for r in rows[-lines:]]
    else:
        out = [r[:width] for r in rows]
    return "\n".join(out) if out else "(empty)"


def differences(a: str, b: str, limit: int = 30) -> list[str]:
    d = [ln[:200] for ln in difflib.unified_diff(a.splitlines(), b.splitlines(), "submission", "reference", n=0, lineterm="")
         if not ln.startswith(("---", "+++", "@@"))]
    return d[:limit] + ([f"... ({len(d) - limit} more differing lines)"] if len(d) > limit else [])


def result(same: bool, detail: str = "") -> None:
    print(f"RESULT: {'SAME' if same else 'DIFFERENT'}{' ' + detail if detail else ''}")


def result_status(status: str, detail: str = "") -> None:
    print(f"RESULT: {status}{' ' + detail if detail else ''}")


def compare_texts(texts: list[str | None], lines: int, *, use_tail: bool = False, check_final_nl: bool = False) -> None:
    excerpt = tail if use_tail else head
    for (name, *_), t in zip(SIDES, texts):
        nl_info = ""
        if check_final_nl and t is not None:
            nl_info = f", trailing_newline={'yes' if t.endswith(chr(10)) else 'no'}"
        print(f"--- {name} ({'no text' if t is None else f'{len(t.splitlines())} lines{nl_info}'})")
        print(excerpt(t or "", lines))
    a, b = texts
    if a is None or b is None:
        result(False, "(one side has no text)")
    elif a == b:
        result(True)
    else:
        d = differences(a, b)
        if not d and check_final_nl and a.endswith("\n") != b.endswith("\n"):
            result(False, "(trailing newline differs)")
        else:
            result(False, "; lines only in the submission (-) and only in the reference (+):")
            print("\n".join(d))


def decode_png(data: bytes):
    """Verify PNG container signature/format and fully decode to RGB Image + summary string."""
    if not data.startswith(PNG_SIG):
        return None, "not a PNG (missing 8-byte PNG signature)"
    try:
        from PIL import Image
    except ImportError:
        return None, "PIL unavailable to decode PNG"
    try:
        img = Image.open(io.BytesIO(data))
        if img.format != "PNG":
            return None, f"not a PNG (detected format {img.format!r})"
        orig_mode = img.mode
        img.load()
        rgb = img.convert("RGB")
    except Exception as e:  # noqa: BLE001
        return None, f"PNG decode failed: {e}"
    try:
        import numpy as np
        arr = np.asarray(rgb, dtype=int)
        bg = arr[0, 0]
        fg = int((np.abs(arr - bg).sum(axis=2) > 24).sum())
        total = arr.shape[0] * arr.shape[1]
        pct = (100.0 * fg / total) if total else 0.0
        summary = (f"decoded PNG: {rgb.width}x{rgb.height} ({orig_mode}), "
                   f"bg=({int(bg[0])},{int(bg[1])},{int(bg[2])}), foreground={fg}/{total} px ({pct:.1f}%)")
    except ImportError:
        summary = f"decoded PNG: {rgb.width}x{rgb.height} ({orig_mode})"
    return rgb, summary


def compare_png_bytes(
    sub_data: bytes,
    ref_data: bytes,
    *,
    iou_min: float = 0.90,
    col_max: float = 0.08,
    size_tol: float = 0.05,
) -> tuple[bool, str, str, str]:
    """Decode and compare two exported PNGs by format, dimensions, and tolerant pixel metrics."""
    sub_img, sub_info = decode_png(sub_data)
    ref_img, ref_info = decode_png(ref_data)
    if sub_img is None or ref_img is None:
        why = []
        if sub_img is None:
            why.append(f"submission: {sub_info}")
        if ref_img is None:
            why.append(f"reference: {ref_info}")
        return False, "; ".join(why), sub_info, ref_info
    import numpy as np
    from PIL import Image

    sw, sh = sub_img.size
    rw, rh = ref_img.size
    resized_note = ""
    if (sw, sh) != (rw, rh):
        if rw == 0 or rh == 0 or abs(sw - rw) / rw > size_tol or abs(sh - rh) / rh > size_tol:
            return False, f"dimensions differ: {sw}x{sh} vs {rw}x{rh}", sub_info, ref_info
        sub_cmp = sub_img.resize((rw, rh), Image.Resampling.LANCZOS)
        resized_note = f" (resized {sw}x{sh}->{rw}x{rh})"
    else:
        sub_cmp = sub_img

    as_ = np.asarray(sub_cmp, dtype=int)
    ar = np.asarray(ref_img, dtype=int)
    bgs, bgr = as_[0, 0], ar[0, 0]
    bg_diff = float(np.abs(bgs - bgr).max()) / 255.0
    ms = np.abs(as_ - bgs).sum(axis=2) > 24
    mr = np.abs(ar - bgr).sum(axis=2) > 24
    union = ms | mr
    if not union.any():
        ok = bg_diff <= col_max
        return ok, f"both empty, bg_diff={bg_diff:.3f}{resized_note}", sub_info, ref_info
    if mr.any() and not ms.any():
        return False, f"submission PNG is blank while reference has {int(mr.sum())} foreground pixels{resized_note}", sub_info, ref_info
    iou = float((ms & mr).sum()) / float(union.sum())
    col = float(np.abs(as_ - ar)[union].mean()) / 255.0
    ok = bg_diff <= col_max and iou >= iou_min and col <= col_max
    detail = f"fg_iou={iou:.4f} (min {iou_min:.2f}), colour_diff={col:.3f} (max {col_max:.2f}), bg_diff={bg_diff:.3f}{resized_note}"
    return ok, detail, sub_info, ref_info


def _update_bounds(bounds: list[list[float]] | None, x: float, y: float, z: float) -> list[list[float]]:
    if bounds is None:
        return [[x, x], [y, y], [z, z]]
    if x < bounds[0][0]:
        bounds[0][0] = x
    if x > bounds[0][1]:
        bounds[0][1] = x
    if y < bounds[1][0]:
        bounds[1][0] = y
    if y > bounds[1][1]:
        bounds[1][1] = y
    if z < bounds[2][0]:
        bounds[2][0] = z
    if z > bounds[2][1]:
        bounds[2][1] = z
    return bounds


def _tri_area_vol(p0: tuple[float, float, float], p1: tuple[float, float, float],
                  p2: tuple[float, float, float]) -> tuple[float, float]:
    e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cx = e1y * e2z - e1z * e2y
    cy = e1z * e2x - e1x * e2z
    cz = e1x * e2y - e1y * e2x
    area = 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)
    vx = p1[1] * p2[2] - p1[2] * p2[1]
    vy = p1[2] * p2[0] - p1[0] * p2[2]
    vz = p1[0] * p2[1] - p1[1] * p2[0]
    vol = (p0[0] * vx + p0[1] * vy + p0[2] * vz) / 6.0
    return area, vol


def inspect_mesh(ext: str, data: bytes) -> dict:
    """Validate STL, OFF, or OBJ mesh records, finite coordinates, face indices, area, volume, and bounds."""
    bounds: list[list[float]] | None = None
    total_area = 0.0
    total_vol = 0.0
    if ext == "stl":
        if len(data) >= 84:
            ntris = struct.unpack_from("<I", data, 80)[0]
            if len(data) == 84 + 50 * ntris:
                if ntris == 0:
                    return {"ok": False, "error": "binary STL has 0 triangles"}
                off = 84
                for _ in range(ntris):
                    vals = struct.unpack_from("<12f", data, off)
                    off += 50
                    if not all(math.isfinite(v) for v in vals):
                        return {"ok": False, "error": "binary STL contains non-finite coordinates"}
                    p0 = (vals[3], vals[4], vals[5])
                    p1 = (vals[6], vals[7], vals[8])
                    p2 = (vals[9], vals[10], vals[11])
                    for p in (p0, p1, p2):
                        bounds = _update_bounds(bounds, p[0], p[1], p[2])
                    da, dv = _tri_area_vol(p0, p1, p2)
                    total_area += da
                    total_vol += dv
                return {"ok": True, "kind": "binary STL", "faces": ntris, "bounds": bounds,
                        "area": total_area, "volume": total_vol}
        txt = text_of(data)
        if txt is None or not txt.lstrip().lower().startswith("solid"):
            return {"ok": False, "error": "invalid STL (neither valid binary record length nor ASCII solid)"}
        if "endsolid" not in txt.lower():
            return {"ok": False, "error": "ASCII STL missing endsolid"}
        verts: list[tuple[float, float, float]] = []
        for line in txt.splitlines():
            s = line.strip()
            if s.lower().startswith("vertex "):
                parts = s.split()
                if len(parts) != 4:
                    return {"ok": False, "error": f"malformed ASCII STL vertex line: {s[:60]}"}
                try:
                    x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                except ValueError:
                    return {"ok": False, "error": f"non-numeric ASCII STL vertex: {s[:60]}"}
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    return {"ok": False, "error": "ASCII STL contains non-finite coordinates"}
                bounds = _update_bounds(bounds, x, y, z)
                verts.append((x, y, z))
        if not verts or len(verts) % 3 != 0:
            return {"ok": False, "error": f"ASCII STL has invalid vertex count {len(verts)}"}
        for i in range(0, len(verts), 3):
            da, dv = _tri_area_vol(verts[i], verts[i + 1], verts[i + 2])
            total_area += da
            total_vol += dv
        return {"ok": True, "kind": "ASCII STL", "faces": len(verts) // 3, "bounds": bounds,
                "area": total_area, "volume": total_vol}

    if ext == "off":
        txt = text_of(data)
        if txt is None:
            return {"ok": False, "error": "OFF file is binary/unreadable"}
        lines = [ln.split("#", 1)[0].strip() for ln in txt.splitlines()]
        lines = [ln for ln in lines if ln]
        if not lines or not lines[0].split()[0].endswith("OFF"):
            return {"ok": False, "error": "OFF missing OFF/COFF header"}
        hdr = lines[0].split()[1:]
        idx = 1
        if not hdr:
            if len(lines) < 2:
                return {"ok": False, "error": "OFF missing counts line"}
            hdr = lines[1].split()
            idx = 2
        if len(hdr) < 2:
            return {"ok": False, "error": "OFF header missing vertex/face counts"}
        try:
            nv, nf = int(hdr[0]), int(hdr[1])
        except ValueError:
            return {"ok": False, "error": "OFF counts not integers"}
        if nv <= 0 or nf <= 0 or len(lines) < idx + nv + nf:
            return {"ok": False, "error": f"OFF truncated or empty (nv={nv}, nf={nf}, lines={len(lines) - idx})"}
        vlist: list[tuple[float, float, float]] = []
        for ln in lines[idx: idx + nv]:
            parts = ln.split()
            if len(parts) < 3:
                return {"ok": False, "error": "OFF malformed vertex"}
            try:
                x, y, z = float(parts[0]), float(parts[1]), float(parts[2])
            except ValueError:
                return {"ok": False, "error": "OFF non-numeric vertex"}
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                return {"ok": False, "error": "OFF non-finite vertex"}
            bounds = _update_bounds(bounds, x, y, z)
            vlist.append((x, y, z))
        for ln in lines[idx + nv: idx + nv + nf]:
            parts = ln.split()
            try:
                k = int(parts[0])
                fidx = [int(p) for p in parts[1: 1 + k]]
            except (ValueError, IndexError):
                return {"ok": False, "error": "OFF malformed face"}
            if k < 3 or len(fidx) != k or any(i < 0 or i >= nv for i in fidx):
                return {"ok": False, "error": "OFF face index out of range"}
            for j in range(1, k - 1):
                da, dv = _tri_area_vol(vlist[fidx[0]], vlist[fidx[j]], vlist[fidx[j + 1]])
                total_area += da
                total_vol += dv
        return {"ok": True, "kind": "OFF", "vertices": nv, "faces": nf, "bounds": bounds,
                "area": total_area, "volume": total_vol}

    if ext == "obj":
        txt = text_of(data)
        if txt is None:
            return {"ok": False, "error": "OBJ file is binary/unreadable"}
        vlist = []
        nf = 0
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("v "):
                parts = s.split()
                if len(parts) < 4:
                    return {"ok": False, "error": "OBJ malformed vertex"}
                try:
                    x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                except ValueError:
                    return {"ok": False, "error": "OBJ non-numeric vertex"}
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    return {"ok": False, "error": "OBJ non-finite vertex"}
                bounds = _update_bounds(bounds, x, y, z)
                vlist.append((x, y, z))
            elif s.startswith("f "):
                parts = s.split()[1:]
                if len(parts) < 3:
                    return {"ok": False, "error": "OBJ face has fewer than 3 vertices"}
                fidx = []
                nv = len(vlist)
                for tok in parts:
                    try:
                        vi = int(tok.split("/", 1)[0])
                    except ValueError:
                        return {"ok": False, "error": f"OBJ malformed face token {tok!r}"}
                    if vi == 0 or (vi > 0 and vi > nv) or (vi < 0 and -vi > nv):
                        return {"ok": False, "error": f"OBJ face index {vi} out of range (nv={nv})"}
                    fidx.append(vi - 1 if vi > 0 else nv + vi)
                for j in range(1, len(fidx) - 1):
                    da, dv = _tri_area_vol(vlist[fidx[0]], vlist[fidx[j]], vlist[fidx[j + 1]])
                    total_area += da
                    total_vol += dv
                nf += 1
        if not vlist or nf == 0:
            return {"ok": False, "error": f"OBJ is empty (v={len(vlist)}, f={nf})"}
        return {"ok": True, "kind": "OBJ", "vertices": len(vlist), "faces": nf, "bounds": bounds,
                "area": total_area, "volume": total_vol}

    return {"ok": False, "error": f"unsupported mesh extension .{ext}"}


def _fmt_bounds(b: list[list[float]]) -> str:
    return f"[{b[0][0]:.2f}..{b[0][1]:.2f}, {b[1][0]:.2f}..{b[1][1]:.2f}, {b[2][0]:.2f}..{b[2][1]:.2f}]"


def _meshes_match(ms: dict, mr: dict, rel_bounds: float = 0.01, rel_geom: float = 0.02) -> tuple[bool, str]:
    a, b = ms["bounds"], mr["bounds"]
    diag = math.sqrt(sum((b[i][1] - b[i][0]) ** 2 for i in range(3))) or 1.0
    max_d = max(abs(a[i][j] - b[i][j]) for i in range(3) for j in range(2))
    btol = rel_bounds * diag + 1e-4
    if max_d > btol:
        return False, f"bounds differ: max_bound_diff={max_d:.4g} (tol {btol:.4g})"
    as_, ar = ms["area"], mr["area"]
    if abs(as_ - ar) > rel_geom * max(ar, 1e-9) + 1e-6:
        return False, f"surface area differs: {as_:.6g} vs {ar:.6g}"
    vs, vr = ms["volume"], mr["volume"]
    if abs(abs(vs) - abs(vr)) > rel_geom * max(abs(vr), 1e-9) + 1e-6 * (diag ** 3):
        return False, f"volume differs: {abs(vs):.6g} vs {abs(vr):.6g}"
    if abs(vr) > 1e-4 * (diag ** 3) and (vs * vr < 0):
        return False, f"inverted winding: signed volume {vs:.6g} vs {vr:.6g}"
    return True, f"bounds/area/volume match (area={as_:.6g}, vol={abs(vs):.6g}, max_bound_diff={max_d:.4g})"


def cmd_titles(_: list[str]) -> None:
    names = []
    for name, _root, _home, disp in SIDES:
        print(f"--- {name}")
        mine = []
        for wid in run(["xdotool", "search", "--onlyvisible", "--class", "openscad"], disp).split():
            title = run(["xdotool", "getwindowname", wid], disp).strip()
            geo = " ".join(run(["xdotool", "getwindowgeometry", wid], disp).split()[2:])
            if title:
                mine.append(title)
                print(f"window {wid}: {title!r}  {geo}")
        if not mine:
            print("(no visible window)")
        names.append(sorted(mine))
    result(names[0] == names[1] and bool(names[0]), "(window titles)")


def _do_clip(args: list[str], *, raw_mode: bool = False, use_tail: bool = False) -> None:
    lines = int(args[0]) if args else 25
    reads = [run_checked(["xclip", "-o", "-selection", "clipboard"], disp, timeout=5) for *_x, disp in SIDES]
    failed = [(name, err) for (name, *_), (ok, _out, err) in zip(SIDES, reads) if not ok]
    if failed:
        for (name, *_), (ok, out, err) in zip(SIDES, reads):
            print(f"--- {name} ({'unavailable: ' + err if not ok else f'{len(out.splitlines())} lines'})")
            if ok:
                print(head(out, lines))
        msg = ", ".join(f"{n}: {e}" for n, e in failed)
        result_status("UNAVAILABLE", f"(clipboard read failed: {msg})")
        return
    raw_texts = [out for _ok, out, _err in reads]
    if not raw_texts[0] and not raw_texts[1]:
        for name, *_ in SIDES:
            print(f"--- {name} (0 lines)")
            print("(empty)")
        result_status("EMPTY", "(both clipboards are empty; copy content first)")
        return
    if raw_mode:
        compare_texts(raw_texts, lines, use_tail=use_tail, check_final_nl=True)
        return
    texts: list[str | None] = []
    dropped = []
    for t in raw_texts:
        kept, n = as_compared(t)
        texts.append(kept)
        dropped.append(n)
    if any(dropped):
        print(f"(not compared: {dropped[0]} and {dropped[1]} lines about timings, caches and backup files, "
              "which depend on the implementation)")
    if not (texts[0] or "").strip() and not (texts[1] or "").strip():
        for name, *_ in SIDES:
            print(f"--- {name} (0 lines)")
            print("(empty)")
        result_status("EMPTY", "(both clipboards are empty after ignoring timing/cache lines)")
        return
    compare_texts(texts, lines, use_tail=use_tail)


def cmd_clip(args: list[str]) -> None:
    _do_clip(args, raw_mode=False, use_tail=False)


def cmd_clip_raw(args: list[str]) -> None:
    _do_clip(args, raw_mode=True, use_tail=False)


def cmd_clip_tail(args: list[str]) -> None:
    _do_clip(args, raw_mode=False, use_tail=True)


def cmd_png(args: list[str]) -> None:
    rel = args[0]
    datas: list[bytes | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, rel, MAX_BINARY_READ)
        print(f"--- {name} {rel}: {info}")
        datas.append(data)
    if datas[0] is None or datas[1] is None:
        result(False, "(a PNG file is missing or not readable)")
        return
    ok, detail, sub_info, ref_info = compare_png_bytes(datas[0], datas[1])
    print(f"SUBMISSION {sub_info}")
    print(f"REFERENCE  {ref_info}")
    result(ok, f"(decoded PNG pixel comparison: {detail})")


def cmd_file(args: list[str]) -> None:
    rel, lines = args[0], int(args[1]) if len(args) > 1 else 12
    ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
    read_lim = MAX_BINARY_READ if ext in ("png", "stl", "off", "obj") else MAX_READ
    texts: list[str | None] = []
    datas: list[bytes | None] = []
    sums: list[str | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, sha = read_side(name, root, rel, read_lim)
        print(f"--- {name} {rel}: {info}")
        sums.append(sha)
        datas.append(data)
        if data is None:
            texts.append(None)
            continue
        try:
            kind = subprocess.run(["file", "-b", "-"], input=data[:65536], capture_output=True, timeout=10, check=False)
            print(f"type: {kind.stdout.decode(errors='replace').strip()[:160]}")
        except (OSError, subprocess.TimeoutExpired):
            pass
        t = text_of(data)
        texts.append(t)
        if t is not None:
            print(head(t, lines))
    if None in sums or datas[0] is None or datas[1] is None:
        result(False, "(a file is missing or not readable)")
        return
    if ext == "png" or datas[0].startswith(PNG_SIG) or datas[1].startswith(PNG_SIG):
        ok, detail, sub_info, ref_info = compare_png_bytes(datas[0], datas[1])
        print(f"SUBMISSION {sub_info}")
        print(f"REFERENCE  {ref_info}")
        result(ok, f"(decoded PNG pixel comparison: {detail})")
        return
    if ext in ("stl", "off", "obj"):
        ms = inspect_mesh(ext, datas[0])
        mr = inspect_mesh(ext, datas[1])
        for label, m in (("SUBMISSION", ms), ("REFERENCE", mr)):
            if m["ok"]:
                vpart = f", {m['vertices']} vertices" if "vertices" in m else ""
                print(f"{label} mesh: valid {m['kind']}{vpart}, {m['faces']} faces, "
                      f"area={m['area']:.6g}, vol={abs(m['volume']):.6g}, bounds={_fmt_bounds(m['bounds'])}")
            else:
                print(f"{label} mesh: INVALID ({m['error']})")
        if not ms["ok"] or not mr["ok"]:
            result(False, "(invalid or empty mesh)")
            return
        if ms["kind"] != mr["kind"]:
            result(False, f"(mesh format differs: {ms['kind']} vs {mr['kind']})")
            return
        ok_m, mdetail = _meshes_match(ms, mr)
        result(ok_m, f"(valid {ms['kind']} meshes; {mdetail})")
        return
    if ext == "json" and texts[0] is not None and texts[1] is not None:
        try:
            js = json.loads(texts[0])
            jr = json.loads(texts[1])
        except ValueError as e:
            result(False, f"(invalid JSON: {e})")
            return
        if js == jr:
            result(True, "(equivalent JSON)")
        else:
            result(False, "(JSON values differ)")
            ps = json.dumps(js, indent=2, sort_keys=True)
            pr = json.dumps(jr, indent=2, sort_keys=True)
            print("\n".join(differences(ps, pr, 15)))
        return
    if sums[0] == sums[1]:
        result(True, "(byte for byte)")
    else:
        result(False, "(the bytes differ)")
        if texts[0] is not None and texts[1] is not None:
            print("\n".join(differences(texts[0], texts[1], 15)))


def cmd_ls(args: list[str]) -> None:
    rel = args[0] if args else "."
    listings = []
    for name, root, _home, _disp in SIDES:
        rows, err = list_side(name, root, rel)
        print(f"--- {name} {rel}")
        if rows is None:
            print(f"({err or 'no such folder'})")
            listings.append(None)
            continue
        for entry, kind, size in rows[:80]:
            print(f"{kind:4} {size:>10} {entry}")
        if len(rows) > 80:
            print(f"... ({len(rows) - 80} more)")
        listings.append([(e, k) for e, k, _ in rows])
    result(listings[0] is not None and listings[0] == listings[1], "(names; sizes are listed above)")


def cmd_pdf(args: list[str]) -> None:
    infos = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, args[0], MAX_BINARY_READ)
        print(f"--- {name} {args[0]}: {info}")
        if data is None:
            infos.append(None)
            continue
        try:
            p = subprocess.run(["pdfinfo", "-"], input=data, capture_output=True, timeout=10, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"(pdfinfo unavailable: {e})")
            infos.append(None)
            continue
        out = p.stdout.decode(errors="replace")
        keep = [ln for ln in out.splitlines() if ln.split(":")[0] in ("Pages", "Page size", "Page rot", "PDF version")]
        print("\n".join(keep) or "(pdfinfo could not read it)")
        infos.append([ln for ln in keep if ln.startswith(("Pages", "Page size"))])
    result(bool(infos[0]) and infos[0] == infos[1], "(pages and page size)")


def cmd_zip(args: list[str]) -> None:
    rel, member, lines = args[0], args[1], int(args[2]) if len(args) > 2 else 12
    texts: list[str | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, rel, MAX_BINARY_READ)
        print(f"--- {name} {rel}: {info}")
        if data is None:
            texts.append(None)
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                print("members: " + ", ".join(sorted(z.namelist())[:20]))
                with z.open(member) as mf:
                    texts.append(mf.read(MAX_READ).decode("utf-8", errors="replace"))
        except (zipfile.BadZipFile, KeyError, RuntimeError) as e:
            print(f"(cannot read {member}: {type(e).__name__})")
            texts.append(None)
    compare_texts(texts, lines)


def cmd_grep(args: list[str]) -> None:
    needle, rel = args[0], args[1]
    found = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, rel)
        print(f"--- {name} {rel}: {info}")
        t = text_of(data) if data is not None else None
        hits = [f"{n}: {ln[:200]}" for n, ln in enumerate((t or "").splitlines(), 1) if needle in ln]
        print("\n".join(hits[:20]) or "(no line contains it)")
        found.append(hits)
    result(found[0] == found[1] and bool(found[0]), "(matching lines)")


def cmd_conf(args: list[str]) -> None:
    needle = args[0] if args else ""
    found = []
    for name, _root, home, _disp in SIDES:
        data, info, _sha = read_side(name, home, CONF)
        print(f"--- {name} settings: {info}")
        t = text_of(data) if data is not None else None
        hits = sorted(ln[:200] for ln in (t or "").splitlines() if needle in ln)
        print("\n".join(hits[:40]) or "(nothing)")
        found.append(hits)
    result(found[0] == found[1] and bool(found[0]), "(the listed lines)")


def cmd_procs(_: list[str]) -> None:
    counts = [len(run(["pgrep", "-u", str(SUB_UID)]).split()),
              len(run(["pgrep", "-f", "^/opt/gold/bin/openscad"]).split())]
    for (name, *_x), n in zip(SIDES, counts):
        print(f"--- {name}: {n} process(es)")
    result(counts[0] == counts[1], "(process counts)")


COMMANDS = {"titles": (cmd_titles, 0, 0), "clip": (cmd_clip, 0, 1), "clip-raw": (cmd_clip_raw, 0, 1),
            "clip-tail": (cmd_clip_tail, 0, 1), "file": (cmd_file, 1, 2), "png": (cmd_png, 1, 1),
            "ls": (cmd_ls, 0, 1), "pdf": (cmd_pdf, 1, 1), "zip": (cmd_zip, 2, 3),
            "grep": (cmd_grep, 2, 2), "conf": (cmd_conf, 0, 1), "procs": (cmd_procs, 0, 0)}


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] not in COMMANDS:
        print(__doc__.split("\n\n")[2])
        return 2
    fn, lo, hi = COMMANDS[args[0]]
    if not lo <= len(args) - 1 <= hi:
        print(f"show {args[0]}: wrong number of arguments\n" + __doc__.split("\n\n")[2])
        return 2
    try:
        fn(args[1:])
    except ValueError:
        print(f"show {args[0]}: LINES must be a number")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
