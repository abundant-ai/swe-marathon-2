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
  show clip-tail [LINES]      like clip, comparing and showing only the last LINES lines
  show file PATH [LINES]      a file each program wrote: size, type, first lines, decoded PNG
                              pixel comparison for .png, mesh validation for .stl/.off/.obj,
                              semantic JSON comparison for .json
  show png PATH               decode both PNGs, verify format/dimensions/alpha, compare pixels
  show ls [PATH]              the files in each program's working folder (or a subfolder)
  show pdf PATH               page count and page size of a PDF from each program
  show zip PATH MEMBER [LINES]  first lines of one member of a zip (3MF) from each program
  show grep TEXT PATH         lines containing TEXT in a file from each program
  show conf [SECTION/KEY|TEXT]  each program's settings file with enclosing [section] context
  show backups [LINES]        live unsaved-design backup files under ~/.local/share/OpenSCAD/backups
  show procs                  how many processes of each program are running

PATH is relative to the working folders /cua/sub and /cua/ref. Submission-side enumeration and
reads run under UID 10001 using JSON+base64 IPC (never pickle) and resolve every path component
via dir_fd + O_NOFOLLOW relative to a trusted directory descriptor, completely separate from
reference-side reads.
"""

from __future__ import annotations

import base64
import collections
import difflib
import errno
import hashlib
import io
import json
import math
import os
import posixpath
import re
import stat
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib

SIDES = (
    ("SUBMISSION", "/cua/sub", "/cua/home-sub", ":2"),
    ("REFERENCE", "/cua/ref", "/cua/home-ref", ":3"),
)
SUB_UID = int(os.environ.get("OPENSCAD_SUB_UID", "10001"))
XAUTH = "/cua/x/root.xauth"
MAX_READ = 4 << 20
MAX_ZIP_MEMBER_READ = 32 << 20
MAX_BINARY_READ = 64 << 20
MAX_HASH = 1 << 30
CONF = ".config/OpenSCAD/OpenSCAD.conf"
BACKUPS_DIR = ".local/share/OpenSCAD/backups"
BACKUP_ID_RE = re.compile(r"(-backup-)([A-Za-z0-9_.-]+)(\.[A-Za-z0-9]+)$")
OPAQUE_CONF_KEYS = frozenset({"window/state", "window/geometry"})
PNG_SIG = b"\x89PNG\r\n\x1a\n"
# Console lines that report an implementation's timings, caches and backup files. The scripted GUI
# sessions leave them out of console text (gui_grade.py, CONSOLE_NOISE); `clip` does the same.
NOISE = re.compile(
    r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
    r"|CGAL Polyhedrons in cache|CGAL cache size|Used file cache size|Saved backup file)"
)
# Tessellation-dependent mesh counts in console render summaries (matching gui_grade.py, CONSOLE_MESH_COUNTS).
CONSOLE_MESH_COUNTS = re.compile(
    r"(?m)^(\s*(?:Vertices|Facets|Triangles|Halfedges|Edges|Halffacets):)\s*[1-9]\d*\b"
)
_QUOTED_OR_NUM = re.compile(
    r'(?P<str>"(?:\\.|[^"\\])*")|(?P<num>(?<![A-Za-z0-9_])-?\d+\.?\d*(?:[eE][-+]?\d+)?(?![A-Za-z0-9_]))'
)
_PURE_INT = re.compile(r"^-?\d+$")
PLACES = (
    ("/cua/home-sub", "{HOME}"),
    ("/cua/home-ref", "{HOME}"),
    ("/cua/sub", "{WORK}"),
    ("/cua/ref", "{WORK}"),
)
UUID_ATTR = re.compile(r'\b((?:[A-Za-z0-9_]+:)?UUID)="[0-9a-fA-F-]{36}"')
VOLATILE_3MF_META = re.compile(
    r'(<metadata\b[^>]*\bname="(?:CreationDate|ModificationDate)"[^>]*>)[^<]*(</metadata>)',
    re.IGNORECASE,
)
SESSION_HELPER_COMMS = frozenset(
    {
        "dbus-launch",
        "dbus-daemon",
        "at-spi-bus-launcher",
        "at-spi2-registryd",
        "dconf-service",
        "gvfsd",
        "gpg-agent",
        "xdg-desktop-portal",
        "xdg-document-portal",
        "xdg-permission-store",
    }
)
SVG_UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
    "px": 25.4 / 96.0,
    "": None,
}
SVG_DIM_RE = re.compile(
    r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$"
)
SVG_DRAW_TAGS = frozenset(
    {"path", "polygon", "polyline", "rect", "circle", "ellipse", "line"}
)
SVG_NON_RENDER_TAGS = frozenset(
    {
        "defs",
        "clippath",
        "mask",
        "pattern",
        "symbol",
        "marker",
        "metadata",
        "title",
        "desc",
        "style",
        "script",
    }
)
SVG_STYLE_KEYS = frozenset(
    {
        "display",
        "visibility",
        "opacity",
        "fill",
        "stroke",
        "fill-opacity",
        "stroke-opacity",
        "stroke-width",
    }
)
SVG_RGBA_ALPHA_RE = re.compile(
    r"^(?:rgba|hsla)\s*\([^,]+,[^,]+,[^,]+,\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(%?)\s*\)$"
)
SVG_PATH_TOKEN_RE = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
)
SVG_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _svg_path_has_geometry(d: str) -> bool:
    """True only when an SVG path contains a drawing command with non-zero geometric span."""
    tokens = SVG_PATH_TOKEN_RE.findall(d)
    if not tokens:
        return False
    cx = cy = sx = sy = 0.0
    has_pt = False
    cmd: str | None = None
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if len(tok) == 1 and tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                cx, cy = sx, sy
                cmd = None
            continue
        if cmd is None:
            return False
        try:
            if cmd in ("M", "m"):
                if i + 1 >= n:
                    break
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if not (math.isfinite(x) and math.isfinite(y)):
                    return False
                if cmd == "m" and has_pt:
                    cx += x
                    cy += y
                else:
                    cx, cy = x, y
                sx, sy = cx, cy
                has_pt = True
                cmd = "l" if cmd == "m" else "L"
            elif cmd in ("L", "l", "T", "t"):
                if i + 1 >= n:
                    break
                x, y = float(tokens[i]), float(tokens[i + 1])
                i += 2
                if not (math.isfinite(x) and math.isfinite(y)):
                    return False
                nx, ny = (cx + x, cy + y) if cmd.islower() else (x, y)
                if has_pt and (nx != cx or ny != cy):
                    return True
                cx, cy = nx, ny
                has_pt = True
            elif cmd in ("H", "h"):
                x = float(tokens[i])
                i += 1
                if not math.isfinite(x):
                    return False
                nx = cx + x if cmd == "h" else x
                if has_pt and nx != cx:
                    return True
                cx = nx
                has_pt = True
            elif cmd in ("V", "v"):
                y = float(tokens[i])
                i += 1
                if not math.isfinite(y):
                    return False
                ny = cy + y if cmd == "v" else y
                if has_pt and ny != cy:
                    return True
                cy = ny
                has_pt = True
            elif cmd in ("C", "c"):
                if i + 5 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(6)]
                i += 6
                if not all(math.isfinite(v) for v in vals):
                    return False
                pts = (
                    [
                        (cx + vals[0], cy + vals[1]),
                        (cx + vals[2], cy + vals[3]),
                        (cx + vals[4], cy + vals[5]),
                    ]
                    if cmd == "c"
                    else [(vals[0], vals[1]), (vals[2], vals[3]), (vals[4], vals[5])]
                )
                if has_pt and any(px != cx or py != cy for px, py in pts):
                    return True
                cx, cy = pts[-1]
                has_pt = True
            elif cmd in ("S", "s", "Q", "q"):
                if i + 3 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(4)]
                i += 4
                if not all(math.isfinite(v) for v in vals):
                    return False
                pts = (
                    [(cx + vals[0], cy + vals[1]), (cx + vals[2], cy + vals[3])]
                    if cmd.islower()
                    else [(vals[0], vals[1]), (vals[2], vals[3])]
                )
                if has_pt and any(px != cx or py != cy for px, py in pts):
                    return True
                cx, cy = pts[-1]
                has_pt = True
            elif cmd in ("A", "a"):
                if i + 6 >= n:
                    break
                vals = [float(tokens[i + k]) for k in range(7)]
                i += 7
                if not all(math.isfinite(v) for v in vals):
                    return False
                nx, ny = (
                    (cx + vals[5], cy + vals[6]) if cmd == "a" else (vals[5], vals[6])
                )
                if has_pt and (nx != cx or ny != cy):
                    return True
                cx, cy = nx, ny
                has_pt = True
            else:
                return False
        except ValueError:
            return False
    return False


def _svg_el_has_geometry(el: ET.Element) -> bool:
    tag = _ltag(el)
    if tag not in SVG_DRAW_TAGS:
        return False
    if tag == "path":
        return _svg_path_has_geometry(el.attrib.get("d", ""))
    if tag in ("polygon", "polyline"):
        nums = [float(x) for x in SVG_NUM_RE.findall(el.attrib.get("points", ""))]
        if len(nums) < 4:
            return False
        pts = [(nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
        return len(set(pts)) >= 2
    if tag == "rect":
        w, _ = _parse_svg_dim(el.attrib.get("width"))
        h, _ = _parse_svg_dim(el.attrib.get("height"))
        return w is not None and h is not None and w > 0 and h > 0
    if tag == "circle":
        r, _ = _parse_svg_dim(el.attrib.get("r"))
        return r is not None and r > 0
    if tag == "ellipse":
        rx, _ = _parse_svg_dim(el.attrib.get("rx"))
        ry, _ = _parse_svg_dim(el.attrib.get("ry"))
        return rx is not None and ry is not None and rx > 0 and ry > 0
    if tag == "line":
        x1, _ = _parse_svg_dim(el.attrib.get("x1", "0"))
        y1, _ = _parse_svg_dim(el.attrib.get("y1", "0"))
        x2, _ = _parse_svg_dim(el.attrib.get("x2", "0"))
        y2, _ = _parse_svg_dim(el.attrib.get("y2", "0"))
        return None not in (x1, y1, x2, y2) and (x1 != x2 or y1 != y2)
    return False


def _replace_dir_prefix(text: str, prefix: str, placeholder: str) -> str:
    """Replace an absolute directory prefix only at a clean path boundary."""
    if not prefix:
        return text
    clean = prefix.rstrip("/")
    if not clean:
        return text
    pat = re.compile(re.escape(clean) + r"(?=$|[/\"'\s,;:)\]}])")
    return pat.sub(placeholder, text)


def as_compared(
    text: str,
    side: str | None = None,
    *,
    work: str | None = None,
    home: str | None = None,
) -> tuple[str, int]:
    """Clipboard text as `clip` compares it: without timing, cache and backup lines, with
    tessellation-dependent Vertices/Facets counts normalized, and with ONLY the given side's own
    work and home directory prefixes written as {WORK} and {HOME} (on a directory boundary).
    Also returns the number of lines left out."""
    if side is not None and (work is None or home is None):
        for s_name, s_root, s_home, _disp in SIDES:
            if s_name.upper() == side.upper():
                if work is None:
                    work = s_root
                if home is None:
                    home = s_home
                break
    # Replace longer prefix first (e.g. /cua/home-sub before /cua/sub) for ONLY this side.
    replacements = [
        (p, ph) for p, ph in ((home, "{HOME}"), (work, "{WORK}")) if p is not None and p
    ]
    replacements.sort(key=lambda kv: -len(kv[0]))
    for path, name in replacements:
        text = _replace_dir_prefix(text, path, name)
    rows = text.splitlines()
    kept = [CONSOLE_MESH_COUNTS.sub(r"\1 N", r) for r in rows if not NOISE.match(r)]
    return "\n".join(kept), len(rows) - len(kept)


def _encode_ipc(val):
    if isinstance(val, bytes):
        return {"__b64__": base64.b64encode(val).decode("ascii")}
    if isinstance(val, tuple):
        return {"__tuple__": [_encode_ipc(x) for x in val]}
    if isinstance(val, list):
        return [_encode_ipc(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _encode_ipc(v) for k, v in val.items()}
    return val


def _decode_ipc(val):
    if isinstance(val, dict):
        if len(val) == 1 and "__b64__" in val:
            return base64.b64decode(val["__b64__"])
        if len(val) == 1 and "__tuple__" in val:
            return tuple(_decode_ipc(x) for x in val["__tuple__"])
        return {k: _decode_ipc(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_decode_ipc(x) for x in val]
    return val


def _run_as_submission(fn, *args):
    """Run fn(*args) in a forked child dropped to SUB_UID using JSON+base64 IPC (never pickle)."""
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
            payload = {"ok": True, "val": _encode_ipc(fn(*args))}
        except BaseException as e:  # noqa: BLE001
            payload = {"ok": False, "val": f"{type(e).__name__}: {e}"}
        with os.fdopen(w, "wb") as f:
            f.write(json.dumps(payload).encode("utf-8"))
        os._exit(0)
    os.close(w)
    with os.fdopen(r, "rb") as f:
        buf = f.read()
    os.waitpid(pid, 0)
    if not buf:
        raise OSError("confined submission reader terminated unexpectedly")
    try:
        msg = json.loads(buf.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise OSError(f"invalid submission reader IPC payload: {e}") from e
    if not isinstance(msg, dict):
        raise OSError("invalid submission reader IPC payload: expected object")
    if not msg.get("ok"):
        raise OSError(str(msg.get("val", "confined submission reader failed")))
    try:
        return _decode_ipc(msg.get("val"))
    except (ValueError, TypeError) as e:
        raise OSError(f"invalid submission reader IPC value: {e}") from e


def _split_safe_rel(
    rel: str, *, allow_root: bool = False
) -> tuple[list[str] | None, str]:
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


def _read_confined(
    root: str, rel: str, limit: int = MAX_READ
) -> tuple[bytes | None, str, str | None]:
    """Read root/rel using dir_fd + O_NOFOLLOW at every component; regular files only."""
    parts, err = _split_safe_rel(rel, allow_root=False)
    if parts is None:
        return None, err, None
    dir_fd, err = _open_dir_confined(root, parts[:-1])
    if dir_fd is None:
        return None, err, None
    try:
        fd = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd
        )
    except OSError as e:
        if e.errno == errno.ELOOP:
            return None, "not shown: the path goes through a link", None
        if e.errno == errno.ENOENT:
            return None, "missing", None
        return None, f"cannot open: {e.strerror}", None
    finally:
        os.close(dir_fd)
    try:
        st = os.fstat(fd)
    except OSError as e:
        os.close(fd)
        return None, f"cannot stat: {e.strerror}", None
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None, "not a regular file", None
    try:
        f = os.fdopen(fd, "rb")
    except OSError as e:
        try:
            os.close(fd)
        except OSError:
            pass
        return None, f"cannot open: {e.strerror}", None
    with f:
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


def _list_confined(
    root: str, rel: str
) -> tuple[list[tuple[str, str, int]] | None, str]:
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
            kind = (
                "dir"
                if stat.S_ISDIR(st.st_mode)
                else "link"
                if stat.S_ISLNK(st.st_mode)
                else "file"
                if stat.S_ISREG(st.st_mode)
                else "other"
            )
            rows.append((entry, kind, st.st_size if kind == "file" else 0))
        return rows, ""
    finally:
        os.close(dir_fd)


def read_submission(
    root: str, rel: str, limit: int = MAX_READ
) -> tuple[bytes | None, str, str | None]:
    """Read a submission file confined under SUB_UID and dir_fd + O_NOFOLLOW."""
    try:
        return _run_as_submission(_read_confined, root, rel, limit)
    except OSError as e:
        return None, f"cannot open: {e}", None


def read_reference(
    root: str, rel: str, limit: int = MAX_READ
) -> tuple[bytes | None, str, str | None]:
    """Read a reference file via dir_fd + O_NOFOLLOW, completely separate from submission reads."""
    return _read_confined(root, rel, limit)


def list_submission(
    root: str, rel: str
) -> tuple[list[tuple[str, str, int]] | None, str]:
    """Enumerate a submission directory confined under SUB_UID and dir_fd + O_NOFOLLOW."""
    try:
        return _run_as_submission(_list_confined, root, rel)
    except OSError as e:
        return None, f"cannot list: {e}"


def list_reference(
    root: str, rel: str
) -> tuple[list[tuple[str, str, int]] | None, str]:
    """Enumerate a reference directory via dir_fd + O_NOFOLLOW, separate from submission reads."""
    return _list_confined(root, rel)


def read_side(
    side: str, root: str, rel: str, limit: int = MAX_READ
) -> tuple[bytes | None, str, str | None]:
    if side == "SUBMISSION":
        return read_submission(root, rel, limit)
    return read_reference(root, rel, limit)


def list_side(
    side: str, root: str, rel: str
) -> tuple[list[tuple[str, str, int]] | None, str]:
    if side == "SUBMISSION":
        return list_submission(root, rel)
    return list_reference(root, rel)


# Backwards-compatible alias used in unit tests and helpers.
read_inside = read_submission


def text_of(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def run_checked(
    cmd: list[str], display: str | None = None, timeout: float = 8
) -> tuple[bool, str, str]:
    """Run a helper command and report (ok, stdout, error_detail)."""
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
    if display:
        env.update(DISPLAY=display, XAUTHORITY=XAUTH)
    try:
        p = subprocess.run(
            cmd, env=env, capture_output=True, timeout=timeout, check=False
        )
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
        out = [f"... ({len(rows) - lines} earlier lines omitted)"] + [
            r[:width] for r in rows[-lines:]
        ]
    else:
        out = [r[:width] for r in rows]
    return "\n".join(out) if out else "(empty)"


def differences(a: str, b: str, limit: int = 30) -> list[str]:
    d = [
        ln[:200]
        for ln in difflib.unified_diff(
            a.splitlines(), b.splitlines(), "submission", "reference", n=0, lineterm=""
        )
        if not ln.startswith(("---", "+++", "@@"))
    ]
    return d[:limit] + (
        [f"... ({len(d) - limit} more differing lines)"] if len(d) > limit else []
    )


def result(same: bool, detail: str = "") -> None:
    print(f"RESULT: {'SAME' if same else 'DIFFERENT'}{' ' + detail if detail else ''}")


def result_status(status: str, detail: str = "") -> None:
    print(f"RESULT: {status}{' ' + detail if detail else ''}")


def _split_unquoted_numbers(text: str) -> tuple[list[str], list[str]]:
    chunks: list[str] = []
    nums: list[str] = []
    pos = 0
    for m in _QUOTED_OR_NUM.finditer(text):
        if m.group("num") is not None:
            chunks.append(text[pos : m.start()])
            nums.append(m.group("num"))
            pos = m.end()
    chunks.append(text[pos:])
    return chunks, nums


def text_numbers_close(a: str, b: str, rel: float = 1e-6, abs_: float = 1e-9) -> bool:
    """True when text matches outside unquoted floats (pure integers and quoted strings match exact)."""
    ta, na = _split_unquoted_numbers(a)
    tb, nb = _split_unquoted_numbers(b)
    if ta != tb or len(na) != len(nb):
        return False
    for x, y in zip(na, nb):
        if x == y:
            continue
        if _PURE_INT.match(x) and _PURE_INT.match(y):
            return False
        fx, fy = float(x), float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            if fx != fy or math.isnan(fx):
                return False
            continue
        if abs(fx - fy) > max(abs_, rel * max(abs(fx), abs(fy))):
            return False
    return True


def compare_texts(
    texts: list[str | None],
    lines: int,
    *,
    use_tail: bool = False,
    check_final_nl: bool = False,
    float_tol: bool = False,
) -> None:
    excerpt = tail if use_tail else head
    for (name, *_), t in zip(SIDES, texts):
        nl_info = ""
        if check_final_nl and t is not None:
            nl_info = f", trailing_newline={'yes' if t.endswith(chr(10)) else 'no'}"
        print(
            f"--- {name} ({'no text' if t is None else f'{len(t.splitlines())} lines{nl_info}'})"
        )
        print(excerpt(t or "", lines))
    a, b = texts
    if a is None or b is None:
        result(False, "(one side has no text)")
    elif a == b:
        result(True)
    elif float_tol and text_numbers_close(a, b):
        result(True, "(floats within tolerance)")
    else:
        d = differences(a, b)
        if not d and check_final_nl and a.endswith("\n") != b.endswith("\n"):
            result(False, "(trailing newline differs)")
        else:
            result(
                False,
                "; lines only in the submission (-) and only in the reference (+):",
            )
            print("\n".join(d))


def _composite_rgb(rgba, bg_rgba):
    from PIL import Image

    return Image.alpha_composite(Image.new("RGBA", rgba.size, bg_rgba), rgba).convert(
        "RGB"
    )


_PNG_KNOWN_CRITICAL = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND"})
_PNG_COLOR_CHANNELS = {
    0: (1, frozenset({1, 2, 4, 8, 16})),
    2: (3, frozenset({8, 16})),
    3: (1, frozenset({1, 2, 4, 8})),
    4: (2, frozenset({8, 16})),
    6: (4, frozenset({8, 16})),
}
_PNG_ADAM7_PASSES = (
    (0, 8, 0, 8),
    (4, 8, 0, 8),
    (0, 4, 4, 8),
    (2, 4, 0, 4),
    (0, 2, 2, 4),
    (1, 2, 0, 2),
    (0, 1, 1, 2),
)


def _png_expected_decompressed_len(
    width: int, height: int, bit_depth: int, color_type: int, interlace: int
) -> tuple[int | None, str | None]:
    if width <= 0 or width > 0x7FFFFFFF or height <= 0 or height > 0x7FFFFFFF:
        return None, f"invalid PNG IHDR dimensions {width}x{height}"
    spec = _PNG_COLOR_CHANNELS.get(color_type)
    if spec is None:
        return None, f"invalid PNG IHDR color type {color_type}"
    channels, valid_depths = spec
    if bit_depth not in valid_depths:
        return (
            None,
            f"invalid PNG IHDR bit depth {bit_depth} for color type {color_type}",
        )
    bpp_bits = channels * bit_depth
    if interlace == 0:
        row_bytes = (width * bpp_bits + 7) // 8
        return height * (1 + row_bytes), None
    if interlace == 1:
        total = 0
        for xs, xstep, ys, ystep in _PNG_ADAM7_PASSES:
            pw = (width - xs + xstep - 1) // xstep if width > xs else 0
            ph = (height - ys + ystep - 1) // ystep if height > ys else 0
            if pw > 0 and ph > 0:
                total += ph * (1 + (pw * bpp_bits + 7) // 8)
        return total, None
    return None, f"invalid PNG IHDR interlace method {interlace} (expected 0 or 1)"


def _validate_png_chunks(data: bytes) -> str | None:
    """Validate PNG signature, chunk framing, critical chunks, IHDR/IDAT/IEND, CRCs, and exact scanline length."""
    if not data.startswith(PNG_SIG):
        return "not a PNG (missing 8-byte PNG signature)"
    mv = memoryview(data)
    pos = 8
    total = len(data)
    saw_ihdr = False
    saw_idat = False
    saw_iend = False
    expected_decompressed: int | None = None
    ihdr_meta: tuple[int, int, int, int, int] | None = None
    idat_slices = []
    chunk_idx = 0
    while pos < total:
        if pos + 12 > total:
            return f"truncated PNG chunk header at byte {pos}"
        length = struct.unpack(">I", mv[pos : pos + 4])[0]
        if length > 0x7FFFFFFF:
            return f"invalid PNG chunk length {length} at byte {pos}"
        ctype = data[pos + 4 : pos + 8]
        if not all((65 <= b <= 90) or (97 <= b <= 122) for b in ctype):
            return f"invalid PNG chunk type {ctype!r} at byte {pos}"
        if (ctype[0] & 0x20) == 0 and ctype not in _PNG_KNOWN_CRITICAL:
            return f"unknown critical PNG chunk {ctype.decode('ascii')} at byte {pos}"
        end_payload = pos + 8 + length
        end_chunk = end_payload + 4
        if end_chunk > total:
            return f"truncated PNG {ctype.decode('ascii')} chunk at byte {pos}"
        expected_crc = struct.unpack(">I", mv[end_payload:end_chunk])[0]
        actual_crc = zlib.crc32(mv[pos + 4 : end_payload]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            return f"corrupted PNG CRC in {ctype.decode('ascii')} chunk at byte {pos}"
        if chunk_idx == 0:
            if ctype != b"IHDR" or length != 13:
                return f"invalid initial PNG chunk {ctype.decode('ascii')} (expected 13-byte IHDR)"
            ihdr = data[pos + 8 : end_payload]
            width, height = struct.unpack(">II", ihdr[0:8])
            bit_depth, color_type = ihdr[8], ihdr[9]
            if ihdr[10] != 0:
                return f"invalid PNG IHDR compression method {ihdr[10]} (expected 0)"
            if ihdr[11] != 0:
                return f"invalid PNG IHDR filter method {ihdr[11]} (expected 0)"
            if ihdr[12] not in (0, 1):
                return f"invalid PNG IHDR interlace method {ihdr[12]} (expected 0 or 1)"
            expected_decompressed, ihdr_err = _png_expected_decompressed_len(
                width, height, bit_depth, color_type, ihdr[12]
            )
            if ihdr_err is not None:
                return ihdr_err
            ihdr_meta = (width, height, bit_depth, color_type, ihdr[12])
            saw_ihdr = True
        elif ctype == b"IHDR":
            return "duplicate PNG IHDR chunk"
        elif ctype == b"IDAT":
            saw_idat = True
            idat_slices.append(mv[pos + 8 : end_payload])
        elif ctype == b"IEND":
            if length != 0:
                return f"invalid PNG IEND chunk length {length} (expected 0)"
            saw_iend = True
            pos = end_chunk
            break
        pos = end_chunk
        chunk_idx += 1
    if not saw_ihdr:
        return "missing PNG IHDR chunk"
    if not saw_idat:
        return "missing PNG IDAT chunk"
    if not saw_iend:
        return "truncated PNG (missing terminal IEND chunk)"
    if pos != total:
        return f"trailing {total - pos} byte(s) after PNG IEND chunk"
    decomp = zlib.decompressobj()
    total_out = 0
    max_uncompressed = 128 << 20
    if expected_decompressed is not None and expected_decompressed > max_uncompressed:
        return "PNG IHDR dimensions exceed bounded decompression limit"
    try:
        for sl in idat_slices:
            if decomp.eof and len(sl) > 0:
                return "trailing data after PNG IDAT zlib stream"
            out = decomp.decompress(sl, max_uncompressed - total_out + 1)
            total_out += len(out)
            if total_out > max_uncompressed:
                return "PNG IDAT stream exceeds bounded decompression limit"
        tail = decomp.flush()
        total_out += len(tail)
        if total_out > max_uncompressed:
            return "PNG IDAT stream exceeds bounded decompression limit"
    except zlib.error as e:
        return f"corrupted PNG IDAT zlib stream ({e})"
    if not decomp.eof:
        return "truncated PNG IDAT zlib stream (missing zlib end-of-stream trailer)"
    if decomp.unused_data:
        return f"trailing {len(decomp.unused_data)} byte(s) after PNG IDAT zlib stream"
    if expected_decompressed is not None and total_out != expected_decompressed:
        assert ihdr_meta is not None
        w_, h_, bd_, ct_, il_ = ihdr_meta
        return (
            f"PNG IDAT decompressed scanline length {total_out} != expected "
            f"{expected_decompressed} for {w_}x{h_} (color_type={ct_}, bit_depth={bd_}, interlace={il_})"
        )
    return None


def decode_png(data: bytes):
    """Verify PNG container signature/chunks/CRC/IEND/format/single-frame and decode to RGBA Image + summary."""
    chunk_err = _validate_png_chunks(data)
    if chunk_err is not None:
        return None, 0, chunk_err
    try:
        from PIL import Image
    except ImportError:
        return None, 0, "PIL unavailable to decode PNG"
    try:
        img = Image.open(io.BytesIO(data))
        if img.format != "PNG":
            return None, 0, f"not a PNG (detected format {img.format!r})"
        n_frames = int(getattr(img, "n_frames", 1))
        orig_mode = img.mode
        img.load()
        rgba = img.convert("RGBA")
    except Exception as e:  # noqa: BLE001
        return None, 0, f"PNG decode failed: {e}"
    try:
        import numpy as np

        arr = np.asarray(_composite_rgb(rgba, (255, 255, 255, 255)), dtype=int)
        bg = arr[0, 0]
        fg = int((np.abs(arr - bg).sum(axis=2) > 24).sum())
        total = arr.shape[0] * arr.shape[1]
        pct = (100.0 * fg / total) if total else 0.0
        alpha = np.asarray(rgba, dtype=int)[:, :, 3]
        min_a = int(alpha.min()) if alpha.size else 255
        summary = (
            f"decoded PNG: {rgba.width}x{rgba.height} ({orig_mode}, frames={n_frames}, min_alpha={min_a}), "
            f"bg=({int(bg[0])},{int(bg[1])},{int(bg[2])}), foreground={fg}/{total} px ({pct:.1f}%)"
        )
    except ImportError:
        summary = (
            f"decoded PNG: {rgba.width}x{rgba.height} ({orig_mode}, frames={n_frames})"
        )
    return rgba, n_frames, summary


def _compare_rgb_pair(
    sub_rgb, ref_rgb, *, iou_min: float, col_max: float
) -> tuple[bool, str]:
    import numpy as np

    as_ = np.asarray(sub_rgb, dtype=int)
    ar = np.asarray(ref_rgb, dtype=int)
    bgs, bgr = as_[0, 0], ar[0, 0]
    bg_diff = float(np.abs(bgs - bgr).max()) / 255.0
    ms = np.abs(as_ - bgs).sum(axis=2) > 24
    mr = np.abs(ar - bgr).sum(axis=2) > 24
    union = ms | mr
    if not union.any():
        return bg_diff <= col_max, f"both empty, bg_diff={bg_diff:.3f}"
    if mr.any() and not ms.any():
        return (
            False,
            f"submission PNG is blank while reference has {int(mr.sum())} foreground pixels",
        )
    iou = float((ms & mr).sum()) / float(union.sum())
    col = float(np.abs(as_ - ar)[union].mean()) / 255.0
    ok = bg_diff <= col_max and iou >= iou_min and col <= col_max
    return (
        ok,
        f"fg_iou={iou:.4f} (min {iou_min:.2f}), colour_diff={col:.3f} (max {col_max:.2f}), bg_diff={bg_diff:.3f}",
    )


def compare_png_bytes(
    sub_data: bytes,
    ref_data: bytes,
    *,
    iou_min: float = 0.90,
    col_max: float = 0.08,
    size_tol: float = 0.0,
) -> tuple[bool, str, str, str]:
    """Decode and compare two exported PNGs by format, frame count, dimensions, alpha, and pixels."""
    sub_rgba, sub_frames, sub_info = decode_png(sub_data)
    ref_rgba, ref_frames, ref_info = decode_png(ref_data)
    if sub_rgba is None or ref_rgba is None:
        why = []
        if sub_rgba is None:
            why.append(f"submission: {sub_info}")
        if ref_rgba is None:
            why.append(f"reference: {ref_info}")
        return False, "; ".join(why), sub_info, ref_info
    if ref_frames == 1 and sub_frames != 1:
        return (
            False,
            f"submission is multi-frame PNG ({sub_frames} frames) vs static reference",
            sub_info,
            ref_info,
        )
    from PIL import Image

    sw, sh = sub_rgba.size
    rw, rh = ref_rgba.size
    resized_note = ""
    if (sw, sh) != (rw, rh):
        if (
            rw == 0
            or rh == 0
            or abs(sw - rw) / rw > size_tol
            or abs(sh - rh) / rh > size_tol
        ):
            return (
                False,
                f"dimensions differ: {sw}x{sh} vs {rw}x{rh}",
                sub_info,
                ref_info,
            )
        sub_cmp = sub_rgba.resize((rw, rh), Image.Resampling.LANCZOS)
        resized_note = f" (resized {sw}x{sh}->{rw}x{rh})"
    else:
        sub_cmp = sub_rgba

    # Composite RGBA over both white and black backgrounds so transparent PNGs cannot bypass comparison.
    ok_w, det_w = _compare_rgb_pair(
        _composite_rgb(sub_cmp, (255, 255, 255, 255)),
        _composite_rgb(ref_rgba, (255, 255, 255, 255)),
        iou_min=iou_min,
        col_max=col_max,
    )
    if not ok_w:
        return False, f"on-white: {det_w}{resized_note}", sub_info, ref_info
    ok_b, det_b = _compare_rgb_pair(
        _composite_rgb(sub_cmp, (0, 0, 0, 255)),
        _composite_rgb(ref_rgba, (0, 0, 0, 255)),
        iou_min=iou_min,
        col_max=col_max,
    )
    if not ok_b:
        return False, f"on-black: {det_b}{resized_note}", sub_info, ref_info
    return True, f"{det_w}{resized_note}", sub_info, ref_info


def _update_bounds(
    bounds: list[list[float]] | None, x: float, y: float, z: float
) -> list[list[float]]:
    if bounds is None:
        return [[x, x], [y, y], [z, z]]
    bounds[0][0] = min(bounds[0][0], x)
    bounds[0][1] = max(bounds[0][1], x)
    bounds[1][0] = min(bounds[1][0], y)
    bounds[1][1] = max(bounds[1][1], y)
    bounds[2][0] = min(bounds[2][0], z)
    bounds[2][1] = max(bounds[2][1], z)
    return bounds


def _tri_area_vol(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
) -> tuple[float, float]:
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


def _json_strict_equal(a, b) -> bool:
    """Strict JSON structural equality where bool is never equal to int (true != 1, false != 0)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_strict_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def _analyze_triangles(
    tris: list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
        ]
    ],
    bounds: list[list[float]] | None,
) -> dict:
    """Compute surface area, signed volume, topology sanity (duplicate faces, watertightness,
    normal flux closedness), area-weighted centroid, and 6-axis directional projected areas."""
    if not tris or bounds is None:
        return {
            "area": 0.0,
            "volume": 0.0,
            "unique_faces": 0,
            "duplicate_faces": 0,
            "degenerate_faces": 0,
            "strict_degenerate_faces": 0,
            "non_degenerate_faces": 0,
            "unpaired_half_edges": 0,
            "watertight": False,
            "flux_ratio": 0.0,
            "area_centroid": None,
            "dir_area": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        }
    diag = math.sqrt(sum((bounds[i][1] - bounds[i][0]) ** 2 for i in range(3))) or 1.0
    eps = max(diag * 1e-5, 1e-7)
    area_eps = 1e-12 * diag * diag
    strict_v_eps = 1e-12 * diag
    strict_area_eps = 1e-14 * diag * diag

    def qpt(p: tuple[float, float, float]) -> tuple[int, int, int]:
        return (round(p[0] / eps), round(p[1] / eps), round(p[2] / eps))

    total_area = 0.0
    total_vol = 0.0
    flux_x = flux_y = flux_z = 0.0
    cx_sum = cy_sum = cz_sum = 0.0
    dir_pos = [0.0, 0.0, 0.0]
    dir_neg = [0.0, 0.0, 0.0]
    seen_faces: set[tuple[tuple[int, int, int], ...]] = set()
    duplicate_faces = 0
    degenerate_faces = 0
    strict_degenerate_faces = 0
    half_edges: collections.Counter[
        tuple[tuple[int, int, int], tuple[int, int, int]]
    ] = collections.Counter()

    for p0, p1, p2 in tris:
        e1x, e1y, e1z = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        e2x, e2y, e2z = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        e3x, e3y, e3z = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
        nx = 0.5 * (e1y * e2z - e1z * e2y)
        ny = 0.5 * (e1z * e2x - e1x * e2z)
        nz = 0.5 * (e1x * e2y - e1y * e2x)
        da = math.sqrt(nx * nx + ny * ny + nz * nz)
        d01 = math.sqrt(e1x * e1x + e1y * e1y + e1z * e1z)
        d20 = math.sqrt(e2x * e2x + e2y * e2y + e2z * e2z)
        d12 = math.sqrt(e3x * e3x + e3y * e3y + e3z * e3z)
        if (
            d01 <= strict_v_eps
            or d12 <= strict_v_eps
            or d20 <= strict_v_eps
            or da <= strict_area_eps
        ):
            strict_degenerate_faces += 1
        vx = p1[1] * p2[2] - p1[2] * p2[1]
        vy = p1[2] * p2[0] - p1[0] * p2[2]
        vz = p1[0] * p2[1] - p1[1] * p2[0]
        dv = (p0[0] * vx + p0[1] * vy + p0[2] * vz) / 6.0
        total_area += da
        total_vol += dv
        flux_x += nx
        flux_y += ny
        flux_z += nz
        if da > 0.0:
            cx_sum += da * (p0[0] + p1[0] + p2[0]) / 3.0
            cy_sum += da * (p0[1] + p1[1] + p2[1]) / 3.0
            cz_sum += da * (p0[2] + p1[2] + p2[2]) / 3.0
            for idx_axis, ncomp in enumerate((nx, ny, nz)):
                if ncomp >= 0.0:
                    dir_pos[idx_axis] += ncomp
                else:
                    dir_neg[idx_axis] -= ncomp
        q0, q1, q2 = qpt(p0), qpt(p1), qpt(p2)
        if q0 == q1 or q1 == q2 or q0 == q2 or da <= area_eps:
            degenerate_faces += 1
            continue
        fkey = tuple(sorted((q0, q1, q2)))
        if fkey in seen_faces:
            duplicate_faces += 1
        else:
            seen_faces.add(fkey)
        half_edges[(q0, q1)] += 1
        half_edges[(q1, q2)] += 1
        half_edges[(q2, q0)] += 1

    unpaired = 0
    visited_edges: set[tuple[tuple[int, int, int], tuple[int, int, int]]] = set()
    for u, v in half_edges:
        ekey = (u, v) if u <= v else (v, u)
        if ekey in visited_edges:
            continue
        visited_edges.add(ekey)
        unpaired += abs(half_edges[(u, v)] - half_edges[(v, u)])

    flux_norm = math.sqrt(flux_x * flux_x + flux_y * flux_y + flux_z * flux_z)
    flux_ratio = flux_norm / total_area if total_area > 0.0 else 0.0
    area_centroid = (
        (cx_sum / total_area, cy_sum / total_area, cz_sum / total_area)
        if total_area > 0.0
        else None
    )
    unique_faces = len(seen_faces)
    return {
        "area": total_area,
        "volume": total_vol,
        "unique_faces": unique_faces,
        "duplicate_faces": duplicate_faces,
        "degenerate_faces": degenerate_faces,
        "strict_degenerate_faces": strict_degenerate_faces,
        "non_degenerate_faces": len(tris) - strict_degenerate_faces,
        "unpaired_half_edges": unpaired,
        "watertight": unique_faces >= 4 and duplicate_faces == 0 and unpaired == 0,
        "flux_ratio": flux_ratio,
        "area_centroid": area_centroid,
        "dir_area": (
            dir_pos[0],
            dir_neg[0],
            dir_pos[1],
            dir_neg[1],
            dir_pos[2],
            dir_neg[2],
        ),
        "_tris": tris,
    }


def inspect_mesh(ext: str, data: bytes) -> dict:
    """Validate STL, OFF, or OBJ mesh records, finite coordinates, face indices, area, volume, and bounds."""
    bounds: list[list[float]] | None = None
    tris: list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
        ]
    ] = []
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
                        return {
                            "ok": False,
                            "error": "binary STL contains non-finite coordinates",
                        }
                    p0 = (vals[3], vals[4], vals[5])
                    p1 = (vals[6], vals[7], vals[8])
                    p2 = (vals[9], vals[10], vals[11])
                    for p in (p0, p1, p2):
                        bounds = _update_bounds(bounds, p[0], p[1], p[2])
                    tris.append((p0, p1, p2))
                stats = _analyze_triangles(tris, bounds)
                if stats["non_degenerate_faces"] == 0:
                    return {
                        "ok": False,
                        "error": f"binary STL has all {ntris} degenerate/zero-area face(s)",
                    }
                return {
                    "ok": True,
                    "kind": "binary STL",
                    "faces": ntris,
                    "bounds": bounds,
                    **stats,
                }
        txt = text_of(data)
        if txt is None or not txt.lstrip().lower().startswith("solid"):
            return {
                "ok": False,
                "error": "invalid STL (neither valid binary record length nor ASCII solid)",
            }
        state = "start"
        faces = 0
        tri_verts: list[tuple[float, float, float]] = []
        for raw_line in txt.splitlines():
            s = raw_line.strip()
            if not s:
                continue
            parts = s.split()
            head_tok = parts[0].lower()
            if state == "start":
                if head_tok != "solid":
                    return {"ok": False, "error": "ASCII STL must start with solid"}
                state = "solid"
            elif state == "solid":
                if head_tok == "facet":
                    if len(parts) != 5 or parts[1].lower() != "normal":
                        return {
                            "ok": False,
                            "error": f"malformed ASCII STL facet line: {s[:60]}",
                        }
                    try:
                        nvals = [float(parts[2]), float(parts[3]), float(parts[4])]
                    except ValueError:
                        return {
                            "ok": False,
                            "error": f"non-numeric ASCII STL normal: {s[:60]}",
                        }
                    if not all(math.isfinite(v) for v in nvals):
                        return {
                            "ok": False,
                            "error": "ASCII STL contains non-finite normal",
                        }
                    state = "facet"
                elif head_tok == "endsolid":
                    state = "done"
                else:
                    return {
                        "ok": False,
                        "error": f"unexpected ASCII STL line outside facet: {s[:60]}",
                    }
            elif state == "facet":
                if (
                    len(parts) == 2
                    and parts[0].lower() == "outer"
                    and parts[1].lower() == "loop"
                ):
                    tri_verts = []
                    state = "loop"
                else:
                    return {
                        "ok": False,
                        "error": f"ASCII STL expected 'outer loop', got: {s[:60]}",
                    }
            elif state == "loop":
                if head_tok == "vertex":
                    if len(parts) != 4:
                        return {
                            "ok": False,
                            "error": f"malformed ASCII STL vertex line: {s[:60]}",
                        }
                    try:
                        x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                    except ValueError:
                        return {
                            "ok": False,
                            "error": f"non-numeric ASCII STL vertex: {s[:60]}",
                        }
                    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                        return {
                            "ok": False,
                            "error": "ASCII STL contains non-finite coordinates",
                        }
                    bounds = _update_bounds(bounds, x, y, z)
                    tri_verts.append((x, y, z))
                elif head_tok == "endloop" and len(parts) == 1:
                    if len(tri_verts) != 3:
                        return {
                            "ok": False,
                            "error": f"ASCII STL facet has {len(tri_verts)} vertices (expected 3)",
                        }
                    tris.append((tri_verts[0], tri_verts[1], tri_verts[2]))
                    faces += 1
                    state = "after_loop"
                else:
                    return {
                        "ok": False,
                        "error": f"unexpected ASCII STL line in loop: {s[:60]}",
                    }
            elif state == "after_loop":
                if head_tok == "endfacet" and len(parts) == 1:
                    state = "solid"
                else:
                    return {
                        "ok": False,
                        "error": f"ASCII STL expected 'endfacet', got: {s[:60]}",
                    }
            elif state == "done":
                if head_tok == "solid":
                    state = "solid"
                else:
                    return {
                        "ok": False,
                        "error": f"trailing garbage after endsolid: {s[:60]}",
                    }
        if state != "done" or faces == 0:
            return {
                "ok": False,
                "error": f"ASCII STL incomplete or empty (state={state}, faces={faces})",
            }
        stats = _analyze_triangles(tris, bounds)
        if stats["non_degenerate_faces"] == 0:
            return {
                "ok": False,
                "error": f"ASCII STL has all {faces} degenerate/zero-area face(s)",
            }
        return {
            "ok": True,
            "kind": "ASCII STL",
            "faces": faces,
            "bounds": bounds,
            **stats,
        }

    if ext == "off":
        txt = text_of(data)
        if txt is None:
            return {"ok": False, "error": "OFF file is binary/unreadable"}
        lines = [ln.split("#", 1)[0].strip() for ln in txt.splitlines()]
        lines = [ln for ln in lines if ln]
        magic = lines[0].split()[0] if lines else ""
        if not lines or not re.match(r"^(?:ST)?C?N?4?n?OFF$", magic):
            return {"ok": False, "error": "OFF missing valid OFF/COFF header"}
        has_normals = "N" in magic[:-3]
        min_vcols = 6 if has_normals else 3
        hdr = lines[0].split()[1:]
        idx = 1
        if not hdr:
            if len(lines) < 2:
                return {"ok": False, "error": "OFF missing counts line"}
            hdr = lines[1].split()
            idx = 2
        if len(hdr) < 2 or len(hdr) > 3:
            return {
                "ok": False,
                "error": "OFF header missing or extra vertex/face/edge counts",
            }
        try:
            counts = [int(tok) for tok in hdr]
            nv, nf = counts[0], counts[1]
            ne = counts[2] if len(counts) == 3 else 0
        except ValueError:
            return {"ok": False, "error": "OFF counts not integers"}
        if ne < 0:
            return {"ok": False, "error": "OFF edge count negative"}
        if nv <= 0 or nf <= 0 or len(lines) < idx + nv + nf:
            return {
                "ok": False,
                "error": f"OFF truncated or empty (nv={nv}, nf={nf}, lines={len(lines) - idx})",
            }
        vlist: list[tuple[float, float, float]] = []
        for ln in lines[idx : idx + nv]:
            parts = ln.split()
            if len(parts) < min_vcols:
                return {
                    "ok": False,
                    "error": (
                        "OFF malformed vertex (NOFF requires >= 6 floats: coords + normals)"
                        if has_normals
                        else "OFF malformed vertex"
                    ),
                }
            try:
                vals = [float(p) for p in parts[:min_vcols]]
            except ValueError:
                return {"ok": False, "error": "OFF non-numeric vertex"}
            if not all(math.isfinite(v) for v in vals):
                return {"ok": False, "error": "OFF non-finite vertex"}
            x, y, z = vals[0], vals[1], vals[2]
            bounds = _update_bounds(bounds, x, y, z)
            vlist.append((x, y, z))
        for ln in lines[idx + nv : idx + nv + nf]:
            parts = ln.split()
            try:
                k = int(parts[0])
                fidx = [int(p) for p in parts[1 : 1 + k]]
            except (ValueError, IndexError):
                return {"ok": False, "error": "OFF malformed face"}
            if k < 3 or len(fidx) != k or any(i < 0 or i >= nv for i in fidx):
                return {"ok": False, "error": "OFF face index out of range"}
            for j in range(1, k - 1):
                tris.append((vlist[fidx[0]], vlist[fidx[j]], vlist[fidx[j + 1]]))
        stats = _analyze_triangles(tris, bounds)
        if stats["non_degenerate_faces"] == 0:
            return {
                "ok": False,
                "error": f"OFF has all {len(tris)} degenerate/zero-area triangle(s)",
            }
        return {
            "ok": True,
            "kind": "OFF",
            "vertices": nv,
            "faces": nf,
            "bounds": bounds,
            **stats,
        }

    if ext == "obj":
        txt = text_of(data)
        if txt is None:
            return {"ok": False, "error": "OBJ file is binary/unreadable"}
        vlist = []
        nvt = 0
        nvn = 0
        nf = 0
        for raw_line in txt.splitlines():
            s = raw_line.split("#", 1)[0].strip()
            if not s:
                continue
            parts = s.split()
            if parts[0] == "v":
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
            elif parts[0] == "vt":
                if len(parts) < 2:
                    return {"ok": False, "error": "OBJ malformed texcoord"}
                try:
                    tcoords = [float(c) for c in parts[1:]]
                except ValueError:
                    return {"ok": False, "error": "OBJ non-numeric texcoord"}
                if not all(math.isfinite(c) for c in tcoords):
                    return {"ok": False, "error": "OBJ non-finite texcoord"}
                nvt += 1
            elif parts[0] == "vn":
                if len(parts) < 4:
                    return {"ok": False, "error": "OBJ malformed normal"}
                try:
                    nx, ny, nz = float(parts[1]), float(parts[2]), float(parts[3])
                except ValueError:
                    return {"ok": False, "error": "OBJ non-numeric normal"}
                if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
                    return {"ok": False, "error": "OBJ non-finite normal"}
                nvn += 1
            elif parts[0] == "f":
                ftoks = parts[1:]
                if len(ftoks) < 3:
                    return {"ok": False, "error": "OBJ face has fewer than 3 vertices"}
                fidx = []
                nv = len(vlist)
                for tok in ftoks:
                    fields = tok.split("/")
                    if (
                        len(fields) > 3
                        or not fields[0]
                        or (len(fields) == 2 and not fields[1])
                        or (len(fields) == 3 and not fields[2])
                    ):
                        return {
                            "ok": False,
                            "error": f"OBJ malformed face token {tok!r}",
                        }
                    try:
                        vi = int(fields[0])
                        vti = int(fields[1]) if len(fields) > 1 and fields[1] else None
                        vni = int(fields[2]) if len(fields) > 2 else None
                    except ValueError:
                        return {
                            "ok": False,
                            "error": f"OBJ malformed face token {tok!r}",
                        }
                    if vi == 0 or (vi > 0 and vi > nv) or (vi < 0 and -vi > nv):
                        return {
                            "ok": False,
                            "error": f"OBJ face index {vi} out of range (nv={nv})",
                        }
                    if vti is not None and (
                        vti == 0 or (vti > 0 and vti > nvt) or (vti < 0 and -vti > nvt)
                    ):
                        return {
                            "ok": False,
                            "error": f"OBJ texcoord index {vti} out of range (nvt={nvt})",
                        }
                    if vni is not None and (
                        vni == 0 or (vni > 0 and vni > nvn) or (vni < 0 and -vni > nvn)
                    ):
                        return {
                            "ok": False,
                            "error": f"OBJ normal index {vni} out of range (nvn={nvn})",
                        }
                    fidx.append(vi - 1 if vi > 0 else nv + vi)
                for j in range(1, len(fidx) - 1):
                    tris.append((vlist[fidx[0]], vlist[fidx[j]], vlist[fidx[j + 1]]))
                nf += 1
        if not vlist or nf == 0:
            return {"ok": False, "error": f"OBJ is empty (v={len(vlist)}, f={nf})"}
        stats = _analyze_triangles(tris, bounds)
        if stats["non_degenerate_faces"] == 0:
            return {
                "ok": False,
                "error": f"OBJ has all {len(tris)} degenerate/zero-area triangle(s)",
            }
        return {
            "ok": True,
            "kind": "OBJ",
            "vertices": len(vlist),
            "faces": nf,
            "bounds": bounds,
            **stats,
        }

    return {"ok": False, "error": f"unsupported mesh extension .{ext}"}


def _ltag(el: ET.Element) -> str:
    return el.tag.split("}", 1)[-1].lower()


def _parse_svg_dim(raw: str | None) -> tuple[float | None, str | None]:
    if raw is None:
        return None, None
    m = SVG_DIM_RE.match(raw)
    if not m:
        return None, None
    val = float(m.group(1))
    if not math.isfinite(val):
        return None, None
    unit = m.group(2).lower()
    if unit in SVG_UNIT_TO_MM and SVG_UNIT_TO_MM[unit] is not None:
        return val * SVG_UNIT_TO_MM[unit], "mm"
    return val, unit


def _svg_style_map(el: ET.Element) -> dict[str, str]:
    """Combine presentation attributes and inline CSS style declarations (style wins)."""
    out: dict[str, str] = {}
    for k, v in el.attrib.items():
        lk = k.split("}", 1)[-1].strip().lower()
        if lk in SVG_STYLE_KEYS:
            out[lk] = v.strip().lower()
    raw_style = el.attrib.get("style", "")
    if raw_style:
        for decl in raw_style.split(";"):
            if ":" not in decl:
                continue
            k, v = decl.split(":", 1)
            lk = k.strip().lower()
            if lk in SVG_STYLE_KEYS:
                val = v.strip().lower()
                if val.endswith("!important"):
                    val = val[: -len("!important")].strip()
                out[lk] = val
    return out


def _svg_parse_opacity(raw: str | None) -> float:
    if raw is None or raw in ("", "inherit"):
        return 1.0
    s = raw.strip()
    is_pct = s.endswith("%")
    if is_pct:
        s = s[:-1].strip()
    try:
        v = float(s)
    except ValueError:
        return 1.0
    if not math.isfinite(v):
        return 1.0
    if is_pct:
        v /= 100.0
    return max(0.0, min(1.0, v))


def _svg_parse_stroke_width(raw: str | None) -> float:
    if raw is None or raw in ("", "inherit"):
        return 1.0
    v, _ = _parse_svg_dim(raw)
    return v if v is not None else 1.0


def _svg_paint_is_invisible(val: str) -> bool:
    if val in ("none", "transparent"):
        return True
    m = SVG_RGBA_ALPHA_RE.match(val)
    if m:
        try:
            a = float(m.group(1))
            if math.isfinite(a) and a <= 0.0:
                return True
        except ValueError:
            pass
    return False


def _svg_count_visible_elements(root: ET.Element) -> tuple[int, int]:
    """Count visible painted vector shapes and visible <image> elements respecting SVG display/visibility/opacity/paint."""
    id_map: dict[str, ET.Element] = {}
    for el in root.iter():
        eid = el.attrib.get("id") or el.attrib.get(
            "{http://www.w3.org/XML/1998/namespace}id"
        )
        if eid and eid not in id_map:
            id_map[eid] = el

    init_state = {
        "visibility": "visible",
        "opacity": 1.0,
        "fill": "black",
        "stroke": "none",
        "fill-opacity": 1.0,
        "stroke-opacity": 1.0,
        "stroke-width": 1.0,
    }

    def _walk(
        el: ET.Element, state: dict, active_uses: frozenset[str]
    ) -> tuple[int, int]:
        tag = _ltag(el)
        if tag in SVG_NON_RENDER_TAGS:
            return 0, 0
        st = _svg_style_map(el)
        if st.get("display") == "none":
            return 0, 0
        nxt = dict(state)
        vis = st.get("visibility")
        if vis and vis != "inherit":
            nxt["visibility"] = vis
        op = _svg_parse_opacity(st.get("opacity"))
        nxt["opacity"] = state["opacity"] * op
        if nxt["opacity"] <= 0.0:
            return 0, 0
        for key in ("fill", "stroke"):
            val = st.get(key)
            if val and val != "inherit":
                nxt[key] = val
        for key in ("fill-opacity", "stroke-opacity"):
            val = st.get(key)
            if val and val != "inherit":
                nxt[key] = _svg_parse_opacity(val)
        sw = st.get("stroke-width")
        if sw and sw != "inherit":
            nxt["stroke-width"] = _svg_parse_stroke_width(sw)

        if tag == "use":
            href = (
                el.attrib.get("href")
                or el.attrib.get("{http://www.w3.org/1999/xlink}href")
                or ""
            ).strip()
            if href.startswith("#"):
                tid = href[1:]
                target = id_map.get(tid)
                if (
                    target is not None
                    and tid not in active_uses
                    and len(active_uses) < 16
                ):
                    return _walk(target, nxt, active_uses | {tid})
            return 0, 0

        draws = 0
        imgs = 0
        visible = nxt["visibility"] not in ("hidden", "collapse")
        if visible:
            if tag == "image":
                imgs += 1
            elif tag in SVG_DRAW_TAGS and _svg_el_has_geometry(el):
                has_fill = (
                    tag != "line"
                    and not _svg_paint_is_invisible(nxt["fill"])
                    and nxt["fill-opacity"] > 0.0
                )
                has_stroke = (
                    not _svg_paint_is_invisible(nxt["stroke"])
                    and nxt["stroke-opacity"] > 0.0
                    and nxt["stroke-width"] > 0.0
                )
                if has_fill or has_stroke:
                    draws += 1
        for child in el:
            cd, ci = _walk(child, nxt, active_uses)
            draws += cd
            imgs += ci
        return draws, imgs

    return _walk(root, init_state, frozenset())


def _raster_svg(data: bytes, width: int = 600) -> tuple[bytes | None, str]:
    """Rasterize an SVG to transparent RGBA PNG bytes via rsvg-convert (or ImageMagick convert fallback)."""
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.svg")
        out_png = os.path.join(td, "out.png")
        with open(src, "wb") as f:
            f.write(data)
        errs: list[str] = []
        found_tool = False
        for tool, cmd in (
            ("rsvg-convert", ["rsvg-convert", "-w", str(width), "-o", out_png, src]),
            (
                "convert",
                [
                    "convert",
                    "-background",
                    "none",
                    src,
                    "-resize",
                    f"{width}x",
                    f"PNG32:{out_png}",
                ],
            ),
        ):
            try:
                p = subprocess.run(
                    cmd,
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
            except FileNotFoundError:
                errs.append(f"{tool} unavailable")
                continue
            except (OSError, subprocess.TimeoutExpired) as e:
                found_tool = True
                errs.append(f"{tool} failed: {e}")
                continue
            found_tool = True
            if p.returncode == 0 and os.path.isfile(out_png):
                with open(out_png, "rb") as f:
                    return f.read(), ""
            err_msg = p.stderr.decode("utf-8", errors="replace").strip()[:120]
            errs.append(
                f"{tool} exit {p.returncode}" + (f": {err_msg}" if err_msg else "")
            )
        status = "unavailable" if not found_tool else "failed"
        return None, f"SVG rasterization {status} ({'; '.join(errs)})"


def _compare_svg_rasters(
    sub_png: bytes,
    ref_png: bytes,
    *,
    iou_min: float = 0.90,
    col_max: float = 0.10,
    size_tol: float = 0.05,
) -> tuple[bool, str]:
    """Compare two transparent RGBA rasterizations of SVGs, requiring nonblank reference and matching silhouette/appearance."""
    sub_rgba, _sf, sub_info = decode_png(sub_png)
    ref_rgba, _rf, ref_info = decode_png(ref_png)
    if sub_rgba is None or ref_rgba is None:
        return False, f"raster decode failed (sub={sub_info}; ref={ref_info})"
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return True, "raster comparison skipped (PIL/numpy unavailable)"

    sw, sh = sub_rgba.size
    rw, rh = ref_rgba.size
    resized_note = ""
    if (sw, sh) != (rw, rh):
        if (
            rw == 0
            or rh == 0
            or abs(sw - rw) / rw > size_tol
            or abs(sh - rh) / rh > size_tol
        ):
            return False, f"raster dimensions differ: {sw}x{sh} vs {rw}x{rh}"
        sub_cmp = sub_rgba.resize((rw, rh), Image.Resampling.LANCZOS)
        resized_note = f" (resized {sw}x{sh}->{rw}x{rh})"
    else:
        sub_cmp = sub_rgba

    sub_alpha = np.asarray(sub_cmp, dtype=int)[:, :, 3]
    ref_alpha = np.asarray(ref_rgba, dtype=int)[:, :, 3]
    sub_fg = sub_alpha > 16
    ref_fg = ref_alpha > 16
    if not ref_fg.any():
        return False, "reference SVG rendered blank (0 foreground pixels)"
    if not sub_fg.any():
        return (
            False,
            f"submission SVG rendered blank while reference has {int(ref_fg.sum())} foreground pixels",
        )
    union = sub_fg | ref_fg
    iou = float((sub_fg & ref_fg).sum()) / float(union.sum())
    sub_rgb = np.asarray(_composite_rgb(sub_cmp, (128, 128, 128, 255)), dtype=int)
    ref_rgb = np.asarray(_composite_rgb(ref_rgba, (128, 128, 128, 255)), dtype=int)
    col = float(np.abs(sub_rgb - ref_rgb)[union].mean()) / 255.0
    ok = iou >= iou_min and col <= col_max
    return (
        ok,
        (
            f"rendered fg_iou={iou:.4f} (min {iou_min:.2f}), colour_diff={col:.3f} (max {col_max:.2f}), "
            f"fg={int(sub_fg.sum())} vs {int(ref_fg.sum())} px{resized_note}"
        ),
    )


def inspect_svg(data: bytes) -> dict:
    """Parse SVG root physical dimensions, viewBox, and visible painted vector element counts."""
    txt = text_of(data)
    if txt is None:
        return {"ok": False, "error": "SVG is binary/unreadable"}
    try:
        root = ET.fromstring(txt)
    except ET.ParseError as e:
        return {"ok": False, "error": f"unparseable SVG XML: {e}"}
    if _ltag(root) != "svg":
        return {
            "ok": False,
            "error": f"root element is <{_ltag(root)}>, expected <svg>",
        }
    w_raw = root.attrib.get("width")
    h_raw = root.attrib.get("height")
    vb_raw = root.attrib.get("viewBox")
    w_val, w_unit = _parse_svg_dim(w_raw)
    h_val, h_unit = _parse_svg_dim(h_raw)
    vb: list[float] | None = None
    if vb_raw is not None:
        parts = re.split(r"[\s,]+", vb_raw.strip())
        if len(parts) == 4:
            try:
                vals = [float(p) for p in parts]
                if all(math.isfinite(v) for v in vals):
                    vb = vals
            except ValueError:
                vb = None
    draw_count, image_count = _svg_count_visible_elements(root)
    return {
        "ok": True,
        "width_raw": w_raw,
        "height_raw": h_raw,
        "width": (w_val, w_unit),
        "height": (h_val, h_unit),
        "viewBox": vb,
        "viewBox_raw": vb_raw,
        "drawable": draw_count,
        "images": image_count,
        "_data": data,
    }


def _svg_matches(
    ms: dict,
    mr: dict,
    tol: float = 1e-3,
    *,
    sub_data: bytes | None = None,
    ref_data: bytes | None = None,
) -> tuple[bool, str]:
    for axis in ("width", "height"):
        sv, su = ms[axis]
        rv, ru = mr[axis]
        if (sv is None) != (rv is None) or su != ru:
            return (
                False,
                f"SVG {axis} differs: {ms[axis + '_raw']!r} vs {mr[axis + '_raw']!r}",
            )
        if sv is not None and rv is not None and abs(sv - rv) > tol * max(1.0, abs(rv)):
            return (
                False,
                f"SVG {axis} differs: {ms[axis + '_raw']!r} vs {mr[axis + '_raw']!r}",
            )
    if (ms["viewBox"] is None) != (mr["viewBox"] is None):
        return (
            False,
            f"SVG viewBox differs: {ms['viewBox_raw']!r} vs {mr['viewBox_raw']!r}",
        )
    if ms["viewBox"] is not None and mr["viewBox"] is not None:
        scale = max(1.0, abs(mr["viewBox"][2]), abs(mr["viewBox"][3]))
        if any(abs(a - b) > tol * scale for a, b in zip(ms["viewBox"], mr["viewBox"])):
            return (
                False,
                f"SVG viewBox differs: {ms['viewBox_raw']!r} vs {mr['viewBox_raw']!r}",
            )
    if mr.get("images", 0) == 0 and ms.get("images", 0) > 0:
        return (
            False,
            "SVG contains embedded raster <image> where reference is vector-only",
        )
    if (ms["drawable"] > 0) != (mr["drawable"] > 0):
        return (
            False,
            f"SVG drawable count mismatch: {ms['drawable']} vs {mr['drawable']}",
        )
    if mr["drawable"] == 0:
        return False, "reference SVG has no visible painted geometry"

    s_bytes = sub_data if sub_data is not None else ms.get("_data")
    r_bytes = ref_data if ref_data is not None else mr.get("_data")
    raster_note = ""
    if isinstance(s_bytes, bytes) and isinstance(r_bytes, bytes):
        png_sub, err_sub = _raster_svg(s_bytes)
        png_ref, err_ref = _raster_svg(r_bytes)
        if png_sub is not None and png_ref is not None:
            ok_r, det_r = _compare_svg_rasters(png_sub, png_ref)
            if not ok_r:
                return False, f"SVG rendered appearance mismatch: {det_r}"
            raster_note = f"; {det_r}"
        elif png_ref is not None and png_sub is None:
            return False, f"submission SVG failed to rasterize: {err_sub}"
        elif png_ref is None and "unavailable" not in err_ref:
            return False, f"reference SVG failed to rasterize: {err_ref}"
        elif err_sub or err_ref:
            raster_note = f"; raster skipped ({err_ref or err_sub})"

    return (
        True,
        (
            f"SVG dimensions/viewBox match (width={ms['width_raw']!r}, height={ms['height_raw']!r}, "
            f"viewBox={ms['viewBox_raw']!r}, drawable={ms['drawable']}{raster_note})"
        ),
    )


def _apply_3mf_xform(
    pt: tuple[float, float, float], xform: tuple[float, ...] | None
) -> tuple[float, float, float]:
    if not xform or len(xform) != 12:
        return pt
    x, y, z = pt
    return (
        x * xform[0] + y * xform[3] + z * xform[6] + xform[9],
        x * xform[1] + y * xform[4] + z * xform[7] + xform[10],
        x * xform[2] + y * xform[5] + z * xform[8] + xform[11],
    )


def _compose_3mf_xform(
    a: tuple[float, ...] | None, b: tuple[float, ...] | None
) -> tuple[float, ...] | None:
    if a is None:
        return b
    if b is None:
        return a
    # Row-vector composition: (p * a) * b
    m = [0.0] * 12
    for r in range(3):
        for c in range(3):
            m[r * 3 + c] = sum(a[r * 3 + k] * b[k * 3 + c] for k in range(3))
    for c in range(3):
        m[9 + c] = a[9] * b[c] + a[10] * b[3 + c] + a[11] * b[6 + c] + b[9 + c]
    return tuple(m)


def _xform_3mf_det(xf: tuple[float, ...] | None) -> float:
    if not xf or len(xf) != 12:
        return 1.0
    return (
        xf[0] * (xf[4] * xf[8] - xf[5] * xf[7])
        - xf[1] * (xf[3] * xf[8] - xf[5] * xf[6])
        + xf[2] * (xf[3] * xf[7] - xf[4] * xf[6])
    )


def _parse_3mf_xform(raw: str | None) -> tuple[tuple[float, ...] | None, str | None]:
    if raw is None:
        return None, None
    parts = raw.split()
    if len(parts) != 12:
        return None, f"malformed 3MF transform {raw!r} (expected 12 finite floats)"
    try:
        vals = tuple(float(v) for v in parts)
    except ValueError:
        return None, f"non-numeric 3MF transform {raw!r}"
    if not all(math.isfinite(v) for v in vals):
        return None, f"non-finite 3MF transform {raw!r}"
    return vals, None


_THREE_MF_CORE_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_THREE_MF_CORE_GEOM_TAGS = frozenset(
    {
        "model",
        "resources",
        "object",
        "mesh",
        "vertices",
        "vertex",
        "triangles",
        "triangle",
        "components",
        "component",
        "build",
        "item",
    }
)


def _tag_ns_local(el: ET.Element) -> tuple[str, str]:
    tag = el.tag
    if isinstance(tag, str) and tag.startswith("{") and "}" in tag:
        ns, local = tag[1:].split("}", 1)
        return ns, local.lower()
    return "", str(tag).lower()


def _validate_3mf_part_ns(part_root: ET.Element, part_label: str) -> str | None:
    ns, local = _tag_ns_local(part_root)
    if local != "model":
        return f"root element is <{local}> in {part_label!r}, expected <model>"
    if ns != _THREE_MF_CORE_NS:
        return (
            f"invalid 3MF core XML namespace {ns!r} on <model> in {part_label!r} "
            f"(expected {_THREE_MF_CORE_NS!r})"
        )
    for el in part_root.iter():
        ens, eloc = _tag_ns_local(el)
        if eloc in _THREE_MF_CORE_GEOM_TAGS and ens != _THREE_MF_CORE_NS:
            return (
                f"invalid 3MF core XML namespace {ens!r} on <{eloc}> in {part_label!r} "
                f"(expected {_THREE_MF_CORE_NS!r})"
            )
    return None


def inspect_3mf_model(
    raw_txt: str,
    *,
    zf: zipfile.ZipFile | None = None,
    model_path: str = "3D/3dmodel.model",
) -> dict:
    """Parse 3MF .model XML (and external p:path component parts) for unit, metadata, and geometry."""
    try:
        root = ET.fromstring(raw_txt)
    except ET.ParseError as e:
        return {"ok": False, "error": f"unparseable XML: {e}"}
    norm_root_path = posixpath.normpath(model_path.replace("\\", "/").lstrip("/"))
    ns_err = _validate_3mf_part_ns(root, norm_root_path)
    if ns_err is not None:
        return {"ok": False, "error": ns_err}
    archive_names = set(zf.namelist()) if zf is not None else {norm_root_path}
    unit = root.attrib.get("unit", "millimeter")
    meta = sorted(
        (el.attrib.get("name", ""), (el.text or "").strip())
        for el in root.iter()
        if _tag_ns_local(el) == (_THREE_MF_CORE_NS, "metadata")
        and el.attrib.get("name", "").lower()
        not in ("creationdate", "modificationdate")
    )
    objects: dict[
        tuple[str, str],
        tuple[
            list[tuple[float, float, float]],
            list[tuple[int, int, int]],
            list[tuple[str, str, tuple[float, ...] | None]],
        ],
    ] = {}
    parsed_parts: set[str] = set()

    def _resolve_ext_path(
        attrib: dict[str, str], default_part: str
    ) -> tuple[str | None, str | None, str | None]:
        c_part = default_part
        ext_p: str | None = None
        for ak, av in attrib.items():
            if ak.split("}", 1)[-1].lower() == "path":
                raw_p = (av or "").strip()
                if not raw_p:
                    return None, None, "empty 3MF external model path"
                norm_p = posixpath.normpath(raw_p.replace("\\", "/").lstrip("/"))
                if (
                    not norm_p
                    or norm_p in (".", "..")
                    or norm_p.startswith("../")
                    or not norm_p.lower().endswith(".model")
                ):
                    return None, None, f"invalid 3MF component model path {raw_p!r}"
                if norm_p not in archive_names:
                    return (
                        None,
                        None,
                        f"broken 3MF component model path {raw_p!r} (part {norm_p!r} missing)",
                    )
                c_part = norm_p
                ext_p = norm_p
        return c_part, ext_p, None

    def parse_part(part_path: str, part_root: ET.Element | None = None) -> str | None:
        if part_path in parsed_parts:
            return None
        parsed_parts.add(part_path)
        if part_root is None:
            if zf is None:
                return f"cannot load external 3MF part {part_path!r} without archive"
            try:
                with zf.open(part_path) as pf:
                    ptxt = pf.read(MAX_ZIP_MEMBER_READ).decode(
                        "utf-8", errors="replace"
                    )
                part_root = ET.fromstring(ptxt)
            except (
                KeyError,
                ET.ParseError,
                zipfile.BadZipFile,
                RuntimeError,
                zlib.error,
                EOFError,
                OSError,
            ) as e:
                return f"unparseable external 3MF part {part_path!r}: {e}"
            ext_ns_err = _validate_3mf_part_ns(part_root, part_path)
            if ext_ns_err is not None:
                return ext_ns_err
        ext_parts: list[str] = []
        for el in part_root.iter():
            if _ltag(el) != "object" or "id" not in el.attrib:
                continue
            oid = el.attrib["id"]
            verts: list[tuple[float, float, float]] = []
            tris: list[tuple[int, int, int]] = []
            comps: list[tuple[str, str, tuple[float, ...] | None]] = []
            for ch in el:
                clt = _ltag(ch)
                if clt == "mesh":
                    for mch in ch:
                        mlt = _ltag(mch)
                        if mlt == "vertices":
                            for v in mch:
                                if _ltag(v) == "vertex":
                                    try:
                                        x = float(v.attrib["x"])
                                        y = float(v.attrib["y"])
                                        z = float(v.attrib["z"])
                                    except (KeyError, ValueError):
                                        return "malformed 3MF vertex"
                                    if not (
                                        math.isfinite(x)
                                        and math.isfinite(y)
                                        and math.isfinite(z)
                                    ):
                                        return "non-finite 3MF vertex"
                                    verts.append((x, y, z))
                        elif mlt == "triangles":
                            for t in mch:
                                if _ltag(t) == "triangle":
                                    try:
                                        v1 = int(t.attrib["v1"])
                                        v2 = int(t.attrib["v2"])
                                        v3 = int(t.attrib["v3"])
                                    except (KeyError, ValueError):
                                        return "malformed 3MF triangle"
                                    tris.append((v1, v2, v3))
                elif clt == "components":
                    for c in ch:
                        if _ltag(c) == "component":
                            raw_cid = (c.attrib.get("objectid") or "").strip()
                            if not raw_cid:
                                return "3MF <component> missing objectid"
                            c_part, ext_p, p_err = _resolve_ext_path(
                                c.attrib, part_path
                            )
                            if p_err is not None or c_part is None:
                                return p_err or "invalid 3MF component path"
                            cx, xf_err = _parse_3mf_xform(c.attrib.get("transform"))
                            if xf_err is not None:
                                return xf_err
                            if ext_p is not None:
                                ext_parts.append(ext_p)
                            comps.append((c_part, raw_cid, cx))
            nv = len(verts)
            for v1, v2, v3 in tris:
                if not (0 <= v1 < nv and 0 <= v2 < nv and 0 <= v3 < nv):
                    return "3MF triangle index out of range"
            objects[(part_path, oid)] = (verts, tris, comps)
        for ep in ext_parts:
            err = parse_part(ep)
            if err is not None:
                return err
        return None

    part_err = parse_part(norm_root_path, root)
    if part_err is not None:
        return {"ok": False, "error": part_err}

    build_items: list[tuple[str, str, tuple[float, ...] | None]] = []
    build_ext_parts: list[str] = []
    for el in root.iter():
        if _ltag(el) == "build":
            for it in el:
                if _ltag(it) == "item":
                    raw_oid = (it.attrib.get("objectid") or "").strip()
                    if not raw_oid:
                        return {
                            "ok": False,
                            "error": "3MF <build><item> missing objectid",
                        }
                    b_part, ext_p, p_err = _resolve_ext_path(it.attrib, norm_root_path)
                    if p_err is not None or b_part is None:
                        return {
                            "ok": False,
                            "error": p_err or "invalid 3MF build item path",
                        }
                    bxf, xf_err = _parse_3mf_xform(it.attrib.get("transform"))
                    if xf_err is not None:
                        return {"ok": False, "error": xf_err}
                    if ext_p is not None:
                        build_ext_parts.append(ext_p)
                    build_items.append((b_part, raw_oid, bxf))
    for ep in build_ext_parts:
        err = parse_part(ep)
        if err is not None:
            return {"ok": False, "error": err}

    bounds: list[list[float]] | None = None
    inst_tris: list[
        tuple[
            tuple[float, float, float],
            tuple[float, float, float],
            tuple[float, float, float],
        ]
    ] = []
    total_faces = 0
    total_verts = 0
    missing_ref: tuple[str, str] | None = None

    def walk(
        key: tuple[str, str],
        xf: tuple[float, ...] | None,
        seen: frozenset[tuple[str, str]],
    ) -> None:
        nonlocal bounds, total_faces, total_verts, missing_ref
        if key not in objects:
            missing_ref = key
            return
        if key in seen:
            return
        seen = seen | {key}
        verts, tris, comps = objects[key]
        if verts and tris:
            tverts = [_apply_3mf_xform(p, xf) for p in verts]
            mirrored = _xform_3mf_det(xf) < 0.0
            total_verts += len(tverts)
            for p in tverts:
                bounds = _update_bounds(bounds, p[0], p[1], p[2])
            for v1, v2, v3 in tris:
                if mirrored:
                    inst_tris.append((tverts[v1], tverts[v3], tverts[v2]))
                else:
                    inst_tris.append((tverts[v1], tverts[v2], tverts[v3]))
                total_faces += 1
        for c_part, cid, cx in comps:
            walk((c_part, cid), _compose_3mf_xform(cx, xf), seen)
            if missing_ref is not None:
                return

    for b_part, oid, xf in build_items:
        walk((b_part, oid), xf, frozenset())
        if missing_ref is not None:
            return {
                "ok": False,
                "error": f"3MF references nonexistent objectid={missing_ref[1]!r} in {missing_ref[0]!r}",
            }

    stats = _analyze_triangles(inst_tris, bounds)
    if total_faces > 0 and stats["non_degenerate_faces"] == 0:
        return {
            "ok": False,
            "error": f"3MF has all {total_faces} degenerate/zero-area face(s)",
        }

    return {
        "ok": True,
        "unit": unit,
        "meta": meta,
        "build_items": len(build_items),
        "vertices": total_verts,
        "faces": total_faces,
        "bounds": bounds,
        **stats,
    }


def _normalise_3mf_excerpt(raw_txt: str) -> str:
    txt = UUID_ATTR.sub(r'\1="{UUID}"', raw_txt)
    return VOLATILE_3MF_META.sub(r"\1{TIMESTAMP}\2", txt)


def _fmt_bounds(b: list[list[float]]) -> str:
    return f"[{b[0][0]:.2f}..{b[0][1]:.2f}, {b[1][0]:.2f}..{b[1][1]:.2f}, {b[2][0]:.2f}..{b[2][1]:.2f}]"


def _point_to_triangles_min_dist(pt, tri_a, tri_b, tri_c):
    """Exact minimum Euclidean distance from point `pt` (3,) to triangles `(tri_a, tri_b, tri_c)` (M, 3)."""
    import numpy as np

    ab = tri_b - tri_a
    ac = tri_c - tri_a
    ap = pt - tri_a
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)

    bp = pt - tri_b
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)

    cp = pt - tri_c
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    closest = np.empty_like(tri_a)
    assigned = np.zeros(len(tri_a), dtype=bool)

    m_a = (d1 <= 0.0) & (d2 <= 0.0)
    closest[m_a] = tri_a[m_a]
    assigned |= m_a

    m_b = (~assigned) & (d3 >= 0.0) & (d4 <= d3)
    closest[m_b] = tri_b[m_b]
    assigned |= m_b

    m_ab = (~assigned) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    if np.any(m_ab):
        denom = d1[m_ab] - d3[m_ab]
        v = np.where(denom != 0.0, d1[m_ab] / denom, 0.0)
        closest[m_ab] = tri_a[m_ab] + v[:, None] * ab[m_ab]
        assigned |= m_ab

    m_c = (~assigned) & (d6 >= 0.0) & (d5 <= d6)
    closest[m_c] = tri_c[m_c]
    assigned |= m_c

    m_ac = (~assigned) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    if np.any(m_ac):
        denom = d2[m_ac] - d6[m_ac]
        w = np.where(denom != 0.0, d2[m_ac] / denom, 0.0)
        closest[m_ac] = tri_a[m_ac] + w[:, None] * ac[m_ac]
        assigned |= m_ac

    m_bc = (~assigned) & (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    if np.any(m_bc):
        num = d4[m_bc] - d3[m_bc]
        denom = num + (d5[m_bc] - d6[m_bc])
        w = np.where(denom != 0.0, num / denom, 0.0)
        closest[m_bc] = tri_b[m_bc] + w[:, None] * (tri_c[m_bc] - tri_b[m_bc])
        assigned |= m_bc

    m_in = ~assigned
    if np.any(m_in):
        denom = va[m_in] + vb[m_in] + vc[m_in]
        inv = np.where(denom != 0.0, 1.0 / denom, 0.0)
        v = vb[m_in] * inv
        w = vc[m_in] * inv
        closest[m_in] = tri_a[m_in] + ab[m_in] * v[:, None] + ac[m_in] * w[:, None]

    diff = closest - pt
    return float(math.sqrt(float(np.min(np.einsum("ij,ij->i", diff, diff)))))


def _mesh_sample_surface_points(tris, max_points: int = 2000):
    """Deterministically sample points lying strictly on mesh triangles (re-triangulation invariant)."""
    import numpy as np

    arr = np.asarray(tris, dtype=float)
    if arr.size == 0:
        return np.empty((0, 3), dtype=float)
    centroids = arr.mean(axis=1)
    verts = arr.reshape(-1, 3)
    # Deduplicate vertices to ~1e-6 precision without sorting randomness
    qverts = np.round(verts * 1e6).astype(np.int64)
    _, uniq_idx = np.unique(qverts, axis=0, return_index=True)
    uniq_idx.sort()
    uverts = verts[uniq_idx]
    half = max_points // 2
    if len(uverts) > half:
        idx_v = np.linspace(0, len(uverts) - 1, half, dtype=int)
        uverts = uverts[idx_v]
    rem = max_points - len(uverts)
    if len(centroids) > rem:
        idx_c = np.linspace(0, len(centroids) - 1, rem, dtype=int)
        centroids = centroids[idx_c]
    return np.vstack([uverts, centroids])


def _mesh_one_way_max_dist(tris_src, tris_dst, max_points: int = 2000) -> float:
    """Exact max point-to-triangle distance from surface samples of tris_src to tris_dst."""
    import numpy as np

    pts = _mesh_sample_surface_points(tris_src, max_points=max_points)
    dst = np.asarray(tris_dst, dtype=float)
    if len(pts) == 0 or len(dst) == 0:
        return 0.0
    tri_a, tri_b, tri_c = dst[:, 0, :], dst[:, 1, :], dst[:, 2, :]
    b_min = dst.min(axis=1)
    b_max = dst.max(axis=1)
    # Fast upper-bound vertex cloud for tight AABB culling
    dst_verts = dst.reshape(-1, 3)
    qverts = np.round(dst_verts * 1e6).astype(np.int64)
    _, uidx = np.unique(qverts, axis=0, return_index=True)
    dst_uverts = dst_verts[uidx]

    max_d = 0.0
    for p in pts:
        # Tight lower bound per triangle via AABB distance
        d_box_vec = np.maximum(0.0, np.maximum(b_min - p, p - b_max))
        d_box_sq = np.einsum("ij,ij->i", d_box_vec, d_box_vec)
        # Fast upper bound from closest triangle AABB's vertices + closest unique vertex
        k0 = int(np.argmin(d_box_sq))
        ub_sq = min(
            float(np.min(np.sum((dst[k0] - p) ** 2, axis=1))),
            float(np.min(np.sum((dst_uverts - p) ** 2, axis=1))),
        )
        cand = np.flatnonzero(d_box_sq <= ub_sq + 1e-12)
        if cand.size == 0:
            cand = np.array([k0], dtype=int)
        d = _point_to_triangles_min_dist(p, tri_a[cand], tri_b[cand], tri_c[cand])
        max_d = max(max_d, d)
    return max_d


def _meshes_match(
    ms: dict, mr: dict, rel_bounds: float = 0.01, rel_geom: float = 0.02
) -> tuple[bool, str]:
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
    if abs(abs(vs) - abs(vr)) > rel_geom * max(abs(vr), 1e-9) + 1e-6 * (diag**3):
        return False, f"volume differs: {abs(vs):.6g} vs {abs(vr):.6g}"
    if abs(vr) > 1e-4 * (diag**3) and (vs * vr < 0):
        return False, f"inverted winding: signed volume {vs:.6g} vs {vr:.6g}"
    if mr.get("duplicate_faces", 0) == 0 and ms.get("duplicate_faces", 0) > 0:
        return (
            False,
            f"mesh has {ms['duplicate_faces']} duplicate face(s) (unique={ms.get('unique_faces')}, total={ms.get('faces')})",
        )
    s_faces = max(1, ms.get("faces", 0))
    if (
        mr.get("strict_degenerate_faces", 0) == 0
        and ms.get("strict_degenerate_faces", 0) > 0
        and (ms["strict_degenerate_faces"] / s_faces) > 0.005
    ):
        return (
            False,
            f"mesh has {ms['strict_degenerate_faces']} degenerate/zero-area face(s) "
            f"({ms['strict_degenerate_faces'] / s_faces:.2%}) on clean reference",
        )
    if mr.get("unique_faces", 0) >= 4 and ms.get("unique_faces", 0) < 4:
        return (
            False,
            f"mesh has too few unique faces ({ms.get('unique_faces')} vs {mr.get('unique_faces')})",
        )
    if mr.get("watertight") and not ms.get("watertight"):
        return (
            False,
            (
                f"mesh is not watertight (unpaired_half_edges={ms.get('unpaired_half_edges')}, "
                f"duplicate_faces={ms.get('duplicate_faces')})"
            ),
        )
    if mr.get("flux_ratio", 1.0) < 1e-3 and ms.get("flux_ratio", 0.0) > 1e-2:
        return (
            False,
            f"mesh is not closed (normal flux ratio={ms['flux_ratio']:.4f})",
        )
    cs, cr = ms.get("area_centroid"), mr.get("area_centroid")
    if cs is not None and cr is not None:
        cdist = math.sqrt(sum((cs[i] - cr[i]) ** 2 for i in range(3)))
        if cdist > 0.02 * diag + 1e-4:
            return False, f"surface centroid differs: dist={cdist:.4g}"
    ds, dr = ms.get("dir_area"), mr.get("dir_area")
    if ds is not None and dr is not None:
        dtol = rel_geom * max(ar, 1e-9) + 1e-6
        if any(abs(x - y) > dtol for x, y in zip(ds, dr)):
            return False, "directional surface area distribution differs"
    ts, tr = ms.get("_tris"), mr.get("_tris")
    spatial_note = ""
    if ts and tr:
        try:
            d_sr = _mesh_one_way_max_dist(ts, tr)
            d_rs = _mesh_one_way_max_dist(tr, ts)
            sym_d = max(d_sr, d_rs)
            stol = 0.002 * diag + 1e-4
            if sym_d > stol:
                return (
                    False,
                    f"surface geometry differs spatially: max_surface_dist={sym_d:.4g} ({sym_d / diag:.4f}*diag, tol {stol:.4g})",
                )
            spatial_note = f", max_surf_dist={sym_d:.4g}"
        except ImportError:
            pass
    return (
        True,
        f"bounds/area/volume/surface match (area={as_:.6g}, vol={abs(vs):.6g}, max_bound_diff={max_d:.4g}{spatial_note})",
    )


# ------------------------------------------------------------------ stdlib DXF inspection
def _dxf_expand_bulge(
    p0: tuple[float, float], p1: tuple[float, float], bulge: float, n_seg: int = 16
) -> list[tuple[float, float]]:
    """Sample intermediate points along a DXF bulge circular arc from p0 to p1 (excluding p0, including p1)."""
    if abs(bulge) <= 1e-9:
        return [p1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord <= 1e-12:
        return [p1]
    theta = 4.0 * math.atan(bulge)
    sin_half = math.sin(theta * 0.5)
    if abs(sin_half) <= 1e-12:
        return [p1]
    radius = chord / (2.0 * abs(sin_half))
    # Distance from midpoint of chord to arc center along left normal
    sag_offset = (chord * 0.5) * (1.0 - bulge * bulge) / (2.0 * bulge)
    mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
    nx, ny = -dy / chord, dx / chord
    cx, cy = mx + nx * sag_offset, my + ny * sag_offset
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    steps = max(4, min(64, math.ceil(abs(theta) / (math.pi / n_seg))))
    pts = [
        (
            cx + radius * math.cos(a0 + theta * k / steps),
            cy + radius * math.sin(a0 + theta * k / steps),
        )
        for k in range(1, steps)
    ]
    pts.append(p1)
    return pts


def _dxf_poly_area(ring: list[tuple[float, float]]) -> float:
    n = len(ring)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return abs(0.5 * s)


def _dxf_ring_perimeter(ring: list[tuple[float, float]]) -> float:
    n = len(ring)
    if n < 2:
        return 0.0
    return sum(
        math.hypot(ring[(i + 1) % n][0] - ring[i][0], ring[(i + 1) % n][1] - ring[i][1])
        for i in range(n)
    )


def _dxf_point_in_ring(
    pt: tuple[float, float], ring: list[tuple[float, float]]
) -> bool:
    px, py = pt
    inside = False
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        if (y0 > py) != (y1 > py):
            x_int = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if px < x_int:
                inside = not inside
    return inside


def _dxf_ring_interior_point(
    ring: list[tuple[float, float]],
) -> tuple[float, float] | None:
    """Return a point strictly inside a simple 2D polygon using horizontal scanline bisection."""
    ys = sorted({p[1] for p in ring})
    if len(ys) < 2:
        return None
    y_scan = 0.5 * (ys[0] + ys[1])
    xs: list[float] = []
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        if (y0 > y_scan) != (y1 > y_scan):
            xs.append(x0 + (y_scan - y0) * (x1 - x0) / (y1 - y0))
    if len(xs) < 2:
        return ring[0]
    xs.sort()
    return (0.5 * (xs[0] + xs[1]), y_scan)


def _dxf_stitch_segments(
    segs: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[list[list[tuple[float, float]]], int]:
    """Assemble connected 2D line segments into closed rings; return (rings, open_segment_count)."""
    if not segs:
        return [], 0
    eps = 1e-5

    def q(p: tuple[float, float]) -> tuple[int, int]:
        return (round(p[0] / eps), round(p[1] / eps))

    adj: dict[tuple[int, int], list[int]] = collections.defaultdict(list)
    qsegs: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for i, (p0, p1) in enumerate(segs):
        a, b = q(p0), q(p1)
        qsegs.append((a, b))
        adj[a].append(i)
        adj[b].append(i)

    used = [False] * len(segs)
    rings: list[list[tuple[float, float]]] = []
    open_count = 0
    for i in range(len(segs)):
        if used[i]:
            continue
        a, b = qsegs[i]
        if a == b:
            used[i] = True
            open_count += 1
            continue
        # Only trace simple degree-2 loops cleanly; non-cycle or branching edges count as open
        used[i] = True
        chain_pts = [segs[i][0], segs[i][1]]
        start_q, cur_q = a, b
        chain_ids = [i]
        closed = False
        while True:
            if cur_q == start_q and len(chain_ids) >= 3:
                closed = True
                break
            nxt = [ei for ei in adj[cur_q] if not used[ei]]
            if not nxt:
                break
            ei = nxt[0]
            used[ei] = True
            chain_ids.append(ei)
            ea, eb = qsegs[ei]
            if ea == cur_q:
                chain_pts.append(segs[ei][1])
                cur_q = eb
            else:
                chain_pts.append(segs[ei][0])
                cur_q = ea
        if closed:
            rings.append(chain_pts[:-1])
        else:
            open_count += len(chain_ids)
    return rings, open_count


def inspect_dxf(data: bytes) -> dict:
    """Pure-stdlib ASCII DXF parser validating ENTITIES, 2D bounds, even-odd area, and perimeter."""
    txt = text_of(data)
    if txt is None:
        return {"ok": False, "error": "DXF is binary/unreadable"}
    lines = txt.splitlines()
    if len(lines) < 4:
        return {"ok": False, "error": "DXF file is too short"}
    pairs: list[tuple[int, str]] = []
    idx = 0
    n = len(lines)
    while idx + 1 < n:
        c_raw = lines[idx].strip()
        val = lines[idx + 1].strip()
        idx += 2
        if not c_raw:
            continue
        try:
            code = int(c_raw)
        except ValueError:
            return {"ok": False, "error": f"invalid DXF group code {c_raw!r}"}
        pairs.append((code, val))

    # Locate ENTITIES section and require proper ENDSEC and EOF termination
    ent_start = ent_end = -1
    i = 0
    while i < len(pairs):
        if (
            pairs[i][0] == 0
            and pairs[i][1].upper() == "SECTION"
            and i + 1 < len(pairs)
            and pairs[i + 1][0] == 2
            and pairs[i + 1][1].upper() == "ENTITIES"
        ):
            ent_start = i + 2
            j = ent_start
            while j < len(pairs):
                if pairs[j][0] == 0 and pairs[j][1].upper() == "ENDSEC":
                    ent_end = j
                    break
                if pairs[j][0] == 0 and pairs[j][1].upper() == "EOF":
                    break
                j += 1
            break
        i += 1
    if ent_start < 0:
        return {"ok": False, "error": "DXF missing ENTITIES section"}
    if ent_end < 0:
        return {"ok": False, "error": "DXF ENTITIES section missing ENDSEC"}
    if ent_end >= len(pairs) - 1 or pairs[-1][0] != 0 or pairs[-1][1].upper() != "EOF":
        return {"ok": False, "error": "DXF missing EOF"}

    rings: list[list[tuple[float, float]]] = []
    segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    extras: collections.Counter[str] = collections.Counter()
    entity_count = 0

    def _f(v: str) -> float:
        x = float(v)
        if not math.isfinite(x):
            raise ValueError("non-finite coordinate")
        return x

    def _add_poly(
        verts_with_bulge: list[tuple[float, float, float]], closed_flag: bool
    ) -> None:
        if len(verts_with_bulge) < 2:
            extras["DEGENERATE_POLY"] += 1
            return
        pts_raw = [(x, y) for x, y, _ in verts_with_bulge]
        is_closed = closed_flag or (
            len(pts_raw) >= 4
            and math.hypot(
                pts_raw[0][0] - pts_raw[-1][0], pts_raw[0][1] - pts_raw[-1][1]
            )
            <= 1e-5
        )
        if (
            is_closed
            and len(pts_raw) >= 4
            and math.hypot(
                pts_raw[0][0] - pts_raw[-1][0], pts_raw[0][1] - pts_raw[-1][1]
            )
            <= 1e-5
        ):
            verts_with_bulge = verts_with_bulge[:-1]
        if len(verts_with_bulge) < 2:
            extras["DEGENERATE_POLY"] += 1
            return
        expanded: list[tuple[float, float]] = [
            (verts_with_bulge[0][0], verts_with_bulge[0][1])
        ]
        nv = len(verts_with_bulge)
        edge_count = nv if is_closed else nv - 1
        for k in range(edge_count):
            x0, y0, b0 = verts_with_bulge[k]
            x1, y1, _ = verts_with_bulge[(k + 1) % nv]
            seg_pts = _dxf_expand_bulge((x0, y0), (x1, y1), b0)
            expanded.extend(seg_pts)
        if is_closed:
            if (
                len(expanded) >= 2
                and math.hypot(
                    expanded[0][0] - expanded[-1][0], expanded[0][1] - expanded[-1][1]
                )
                <= 1e-5
            ):
                expanded = expanded[:-1]
            if len(expanded) >= 3:
                rings.append(expanded)
            else:
                extras["DEGENERATE_POLY"] += 1
        else:
            for k in range(len(expanded) - 1):
                segs.append((expanded[k], expanded[k + 1]))

    # Parse entities sequentially
    p_idx = ent_start
    try:
        while p_idx < ent_end:
            code, val = pairs[p_idx]
            if code != 0:
                p_idx += 1
                continue
            etype = val.upper()
            p_idx += 1
            # Collect this entity's pairs up to next code 0
            epairs: list[tuple[int, str]] = []
            while p_idx < ent_end and pairs[p_idx][0] != 0:
                epairs.append(pairs[p_idx])
                p_idx += 1
            if etype == "LWPOLYLINE":
                entity_count += 1
                closed_flag = False
                vlist: list[tuple[float, float, float]] = []
                cur_x: float | None = None
                cur_y: float | None = None
                cur_b = 0.0
                for c, v in epairs:
                    if c == 70:
                        closed_flag = bool(int(float(v)) & 1)
                    elif c == 10:
                        if cur_x is not None and cur_y is not None:
                            vlist.append((cur_x, cur_y, cur_b))
                            cur_y = None
                            cur_b = 0.0
                        cur_x = _f(v)
                    elif c == 20:
                        cur_y = _f(v)
                    elif c == 42:
                        cur_b = _f(v)
                if cur_x is not None and cur_y is not None:
                    vlist.append((cur_x, cur_y, cur_b))
                _add_poly(vlist, closed_flag)
            elif etype == "POLYLINE":
                entity_count += 1
                closed_flag = any(
                    c == 70 and bool(int(float(v)) & 1) for c, v in epairs
                )
                vlist = []
                while p_idx < ent_end:
                    if pairs[p_idx] == (0, "SEQEND"):
                        p_idx += 1
                        while p_idx < ent_end and pairs[p_idx][0] != 0:
                            p_idx += 1
                        break
                    if pairs[p_idx][0] == 0 and pairs[p_idx][1].upper() == "VERTEX":
                        p_idx += 1
                        vx = vy = None
                        vb = 0.0
                        while p_idx < ent_end and pairs[p_idx][0] != 0:
                            vc, vv = pairs[p_idx]
                            if vc == 10:
                                vx = _f(vv)
                            elif vc == 20:
                                vy = _f(vv)
                            elif vc == 42:
                                vb = _f(vv)
                            p_idx += 1
                        if vx is not None and vy is not None:
                            vlist.append((vx, vy, vb))
                    else:
                        break
                _add_poly(vlist, closed_flag)
            elif etype == "LINE":
                entity_count += 1
                d = {c: v for c, v in epairs}
                if all(k in d for k in (10, 20, 11, 21)):
                    segs.append(((_f(d[10]), _f(d[20])), (_f(d[11]), _f(d[21]))))
                else:
                    extras["LINE"] += 1
            elif etype == "CIRCLE":
                entity_count += 1
                d = {c: v for c, v in epairs}
                if all(k in d for k in (10, 20, 40)):
                    cx, cy, r = _f(d[10]), _f(d[20]), abs(_f(d[40]))
                    if r > 0:
                        rings.append(
                            [
                                (
                                    cx + r * math.cos(2 * math.pi * k / 64),
                                    cy + r * math.sin(2 * math.pi * k / 64),
                                )
                                for k in range(64)
                            ]
                        )
                    else:
                        extras["CIRCLE"] += 1
                else:
                    extras["CIRCLE"] += 1
            elif etype == "ARC":
                entity_count += 1
                d = {c: v for c, v in epairs}
                if all(k in d for k in (10, 20, 40, 50, 51)):
                    cx, cy, r = _f(d[10]), _f(d[20]), abs(_f(d[40]))
                    a0 = math.radians(_f(d[50]))
                    a1 = math.radians(_f(d[51]))
                    if a1 <= a0:
                        a1 += 2 * math.pi
                    steps = max(8, math.ceil((a1 - a0) / (math.pi / 32)))
                    pts = [
                        (
                            cx + r * math.cos(a0 + (a1 - a0) * k / steps),
                            cy + r * math.sin(a0 + (a1 - a0) * k / steps),
                        )
                        for k in range(steps + 1)
                    ]
                    for k in range(len(pts) - 1):
                        segs.append((pts[k], pts[k + 1]))
                else:
                    extras["ARC"] += 1
            elif etype not in ("SEQEND", "VERTEX"):
                entity_count += 1
                extras[etype] += 1
    except ValueError as e:
        return {"ok": False, "error": f"malformed DXF entity: {e}"}

    stitched_rings, open_segs = _dxf_stitch_segments(segs)
    rings.extend(stitched_rings)
    if open_segs:
        extras["OPEN_SEGMENTS"] += open_segs

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    for r in rings:
        for x, y in r:
            min_x = min(min_x, x)
            max_x = max(max_x, x)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
    for p0, p1 in segs:
        for x, y in (p0, p1):
            min_x = min(min_x, x)
            max_x = max(max_x, x)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
    bounds2d = (
        [min_x, max_x, min_y, max_y]
        if math.isfinite(min_x) and math.isfinite(min_y)
        else None
    )

    # Even-odd net 2D area over closed rings
    net_area = 0.0
    if rings:
        r_areas = [_dxf_poly_area(r) for r in rings]
        r_pts = [_dxf_ring_interior_point(r) for r in rings]
        for i, (r_area, pt) in enumerate(zip(r_areas, r_pts)):
            if r_area <= 0.0 or pt is None:
                continue
            depth = sum(
                1
                for j, other in enumerate(rings)
                if j != i and r_areas[j] > r_area and _dxf_point_in_ring(pt, other)
            )
            net_area += r_area if (depth % 2 == 0) else -r_area
        net_area = abs(net_area)

    perimeter = sum(_dxf_ring_perimeter(r) for r in rings)
    return {
        "ok": True,
        "entities": entity_count,
        "contours": len(rings),
        "bounds": bounds2d,
        "area": net_area,
        "perimeter": perimeter,
        "extras": dict(sorted(extras.items())),
        "_rings": rings,
    }


def _dxf_raster_symdiff(
    rings_s: list[list[tuple[float, float]]],
    rings_r: list[list[tuple[float, float]]],
    bounds_s: list[float],
    bounds_r: list[float],
    grid: int = 512,
) -> float | None:
    """Compute even-odd 2D spatial symmetric-difference ratio over a shared aspect-preserving raster."""
    try:
        import numpy as np
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    min_x = min(bounds_s[0], bounds_r[0])
    max_x = max(bounds_s[1], bounds_r[1])
    min_y = min(bounds_s[2], bounds_r[2])
    max_y = max(bounds_s[3], bounds_r[3])
    span_x = max_x - min_x
    span_y = max_y - min_y
    span = max(span_x, span_y)
    if span <= 1e-12:
        return 0.0
    pad = 8
    scale = (grid - 2 * pad) / span
    w = max(16, math.ceil(span_x * scale) + 2 * pad)
    h = max(16, math.ceil(span_y * scale) + 2 * pad)

    def render_mask(rings: list[list[tuple[float, float]]]):
        mask = np.zeros((h, w), dtype=np.uint8)
        for ring in rings:
            if len(ring) < 3:
                continue
            pts = [
                (pad + (x - min_x) * scale, pad + (max_y - y) * scale) for x, y in ring
            ]
            im = Image.new("L", (w, h), 0)
            ImageDraw.Draw(im).polygon(pts, fill=1)
            mask ^= np.asarray(im, dtype=np.uint8)
        return mask.astype(bool)

    ms = render_mask(rings_s)
    mr = render_mask(rings_r)
    ref_px = int(mr.sum())
    if ref_px == 0:
        return 0.0 if int(ms.sum()) == 0 else 1.0
    sym_px = int((ms ^ mr).sum())
    return sym_px / ref_px


def _dxf_matches(
    ds: dict, dr: dict, rel_bounds: float = 0.01, rel_geom: float = 0.02
) -> tuple[bool, str]:
    if ds["extras"] != dr["extras"]:
        return (
            False,
            f"unexpected DXF entities: submission={ds['extras']} vs reference={dr['extras']}",
        )
    if (ds["contours"] > 0) != (dr["contours"] > 0) or (ds["entities"] > 0) != (
        dr["entities"] > 0
    ):
        return (
            False,
            (
                f"DXF geometry empty mismatch: submission entities={ds['entities']}/contours={ds['contours']} "
                f"vs reference entities={dr['entities']}/contours={dr['contours']}"
            ),
        )
    if ds["bounds"] is None or dr["bounds"] is None:
        return ds["bounds"] == dr["bounds"], "both empty DXF"
    a, b = ds["bounds"], dr["bounds"]
    diag = math.hypot(b[1] - b[0], b[3] - b[2]) or 1.0
    max_d = max(abs(x - y) for x, y in zip(a, b))
    btol = rel_bounds * diag + 1e-4
    if max_d > btol:
        return False, f"DXF bounds differ: max_bound_diff={max_d:.4g} (tol {btol:.4g})"
    if abs(ds["area"] - dr["area"]) > rel_geom * max(dr["area"], 1e-9) + 1e-4:
        return False, f"DXF area differs: {ds['area']:.6g} vs {dr['area']:.6g}"
    if (
        abs(ds["perimeter"] - dr["perimeter"])
        > rel_geom * max(dr["perimeter"], 1e-9) + 1e-4
    ):
        return (
            False,
            f"DXF perimeter differs: {ds['perimeter']:.6g} vs {dr['perimeter']:.6g}",
        )
    rs, rr = ds.get("_rings"), dr.get("_rings")
    spatial_note = ""
    if rs and rr:
        sym_ratio = _dxf_raster_symdiff(rs, rr, a, b)
        if sym_ratio is not None:
            if sym_ratio > 0.02:
                return (
                    False,
                    f"DXF contour shapes differ spatially: sym_diff_ratio={sym_ratio:.4f} (max 0.02)",
                )
            spatial_note = f", sym_diff={sym_ratio:.4f}"
    return (
        True,
        f"bounds/area/perimeter/shape match (area={ds['area']:.6g}, perimeter={ds['perimeter']:.6g}, max_bound_diff={max_d:.4g}{spatial_note})",
    )


def cmd_titles(_: list[str]) -> None:
    names: list[list[str] | None] = []
    errors: list[str] = []
    for name, _root, _home, disp in SIDES:
        print(f"--- {name}")
        ok, out, err = run_checked(
            ["xdotool", "search", "--onlyvisible", "--class", "openscad"], disp
        )
        # xdotool search exits 1 with empty stderr when no matching window exists (clean empty result).
        if not ok and err != "exit 1":
            print(f"(display unavailable: {err})")
            errors.append(f"{name}: {err}")
            names.append(None)
            continue
        mine = []
        for wid in out.split():
            title = run(["xdotool", "getwindowname", wid], disp).strip()
            geo = " ".join(run(["xdotool", "getwindowgeometry", wid], disp).split()[2:])
            if title:
                mine.append(title)
                print(f"window {wid}: {title!r}  {geo}")
        if not mine:
            print("(no visible window)")
        names.append(sorted(mine))
    if errors:
        result_status("UNAVAILABLE", f"(window query failed: {', '.join(errors)})")
    elif names[0] == names[1] and not names[0]:
        result(True, "(no visible window on either side)")
    else:
        result(names[0] == names[1], "(window titles)")


def _do_clip(
    args: list[str],
    *,
    raw_mode: bool = False,
    use_tail: bool = False,
    float_tol: bool = False,
) -> None:
    lines = int(args[0]) if args else 25
    reads = [
        run_checked(["xclip", "-o", "-selection", "clipboard"], disp, timeout=5)
        for *_x, disp in SIDES
    ]
    failed = [
        (name, err) for (name, *_), (ok, _out, err) in zip(SIDES, reads) if not ok
    ]
    if failed:
        for (name, *_), (ok, out, err) in zip(SIDES, reads):
            print(
                f"--- {name} ({'unavailable: ' + err if not ok else f'{len(out.splitlines())} lines'})"
            )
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
        compare_texts(
            raw_texts,
            lines,
            use_tail=use_tail,
            check_final_nl=not float_tol,
            float_tol=float_tol,
        )
        return
    texts: list[str | None] = []
    dropped = []
    for (s_name, s_root, s_home, _disp), t in zip(SIDES, raw_texts):
        kept, n = as_compared(t, side=s_name, work=s_root, home=s_home)
        texts.append(kept)
        dropped.append(n)
    if any(dropped):
        print(
            f"(not compared: {dropped[0]} and {dropped[1]} lines about timings, caches and backup files, "
            "which depend on the implementation)"
        )
    if not (texts[0] or "").strip() and not (texts[1] or "").strip():
        for name, *_ in SIDES:
            print(f"--- {name} (0 lines)")
            print("(empty)")
        result_status(
            "EMPTY", "(both clipboards are empty after ignoring timing/cache lines)"
        )
        return
    if use_tail:
        # Compare ONLY the displayed normalized tail slice so earlier omitted console history
        # does not cause a false mismatch on identical latest runs.
        sliced: list[str | None] = []
        omitted = []
        for t in texts:
            rows = (t or "").splitlines()
            omitted.append(max(0, len(rows) - lines))
            sliced.append("\n".join(rows[-lines:]) if rows else "")
        if any(omitted):
            print(
                f"(tail comparison: omitted {omitted[0]} and {omitted[1]} earlier lines; comparing last {lines} lines)"
            )
        compare_texts(sliced, lines, use_tail=False)
        return
    compare_texts(texts, lines, use_tail=False)


def cmd_clip(args: list[str]) -> None:
    _do_clip(args, raw_mode=False, use_tail=False)


def cmd_clip_raw(args: list[str]) -> None:
    _do_clip(args, raw_mode=True, use_tail=False)


def cmd_clip_num(args: list[str]) -> None:
    _do_clip(args, raw_mode=True, use_tail=False, float_tol=True)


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
    read_lim = (
        MAX_BINARY_READ
        if ext in ("png", "stl", "off", "obj", "dxf", "svg")
        else MAX_READ
    )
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
            kind = subprocess.run(
                ["file", "-b", "-"],
                input=data[:65536],
                capture_output=True,
                timeout=10,
                check=False,
            )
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
                print(
                    f"{label} mesh: valid {m['kind']}{vpart}, {m['faces']} faces, "
                    f"area={m['area']:.6g}, vol={abs(m['volume']):.6g}, bounds={_fmt_bounds(m['bounds'])}"
                )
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
    if ext == "svg":
        ms = inspect_svg(datas[0])
        mr = inspect_svg(datas[1])
        for label, m in (("SUBMISSION", ms), ("REFERENCE", mr)):
            if m["ok"]:
                print(
                    f"{label} SVG: width={m['width_raw']!r}, height={m['height_raw']!r}, "
                    f"viewBox={m['viewBox_raw']!r}, drawable={m['drawable']}"
                )
            else:
                print(f"{label} SVG: INVALID ({m['error']})")
        if not ms["ok"] or not mr["ok"]:
            result(False, "(invalid SVG)")
            return
        ok_s, sdetail = _svg_matches(ms, mr, sub_data=datas[0], ref_data=datas[1])
        result(ok_s, f"({sdetail})")
        return
    if ext == "dxf":
        ds = inspect_dxf(datas[0])
        dr = inspect_dxf(datas[1])
        for label, d in (("SUBMISSION", ds), ("REFERENCE", dr)):
            if d["ok"]:
                bpart = (
                    f"[{d['bounds'][0]:.2f}..{d['bounds'][1]:.2f}, {d['bounds'][2]:.2f}..{d['bounds'][3]:.2f}]"
                    if d["bounds"] is not None
                    else "none"
                )
                print(
                    f"{label} DXF: valid DXF, {d['entities']} entities ({d['contours']} closed contours), "
                    f"area={d['area']:.6g}, perimeter={d['perimeter']:.6g}, bounds={bpart}"
                )
            else:
                print(f"{label} DXF: INVALID ({d['error']})")
        if not ds["ok"] or not dr["ok"]:
            result(False, "(invalid DXF)")
            return
        ok_d, ddetail = _dxf_matches(ds, dr)
        result(ok_d, f"(valid DXF geometry; {ddetail})")
        return
    if ext == "json" and texts[0] is not None and texts[1] is not None:
        try:
            js = json.loads(texts[0])
            jr = json.loads(texts[1])
        except ValueError as e:
            result(False, f"(invalid JSON: {e})")
            return
        if _json_strict_equal(js, jr):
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
    result(
        listings[0] is not None and listings[0] == listings[1],
        "(names; sizes are listed above)",
    )


def _raster_pdf_first_page(data: bytes) -> tuple[bytes | None, str]:
    """Render page 1 of a PDF to PNG bytes via pdftoppm so blank/mismatched PDFs are caught."""
    import tempfile

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.pdf")
        out_prefix = os.path.join(td, "page")
        with open(src, "wb") as f:
            f.write(data)
        try:
            p = subprocess.run(
                ["pdftoppm", "-png", "-r", "50", "-singlefile", src, out_prefix],
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, f"pdftoppm unavailable: {e}"
        out_png = out_prefix + ".png"
        if p.returncode != 0 or not os.path.isfile(out_png):
            return None, f"pdftoppm failed (exit {p.returncode})"
        with open(out_png, "rb") as f:
            return f.read(), ""


PDF_SIZE_RE = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*x\s*([+-]?\d+(?:\.\d+)?)\s*pts")


def _parse_pdfinfo_summary(out: str) -> dict | None:
    """Parse Pages (int) and Page size (w, h in pts) from pdfinfo stdout."""
    pages: int | None = None
    page_size: tuple[float, float] | None = None
    for ln in out.splitlines():
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "pages":
            try:
                pages = int(v)
            except ValueError:
                pass
        elif k == "page size":
            m = PDF_SIZE_RE.search(v)
            if m:
                w, h = float(m.group(1)), float(m.group(2))
                if math.isfinite(w) and math.isfinite(h):
                    page_size = (w, h)
    if pages is None or page_size is None:
        return None
    return {"pages": pages, "page_size": page_size}


def _dilate_mask_1px(mask):
    """3x3 binary dilation using pure numpy so thin 1px vector strokes tolerate 1px antialiasing."""
    import numpy as np

    h, w = mask.shape
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    for dy in range(3):
        for dx in range(3):
            out |= padded[dy : dy + h, dx : dx + w]
    return out


def _compare_pdf_rasters(
    sub_png: bytes,
    ref_png: bytes,
    *,
    iou_min: float = 0.90,
    col_max: float = 0.08,
    size_tol: float = 0.02,
    max_shift: int = 2,
) -> tuple[bool, str, str, str]:
    """Compare rasterized PDF page 1 while tolerating small (+/-2px) registration or thin-stroke
    antialiasing shifts, while strictly rejecting blank, wrong-dimension, or wrong-artwork PDFs."""
    ok_exact, det_exact, sub_info, ref_info = compare_png_bytes(
        sub_png, ref_png, iou_min=iou_min, col_max=col_max, size_tol=size_tol
    )
    if ok_exact:
        return True, det_exact, sub_info, ref_info
    if (
        "blank" in det_exact
        or "dimensions differ" in det_exact
        or "multi-frame" in det_exact
    ):
        return False, det_exact, sub_info, ref_info
    sub_rgba, _, _ = decode_png(sub_png)
    ref_rgba, _, _ = decode_png(ref_png)
    if sub_rgba is None or ref_rgba is None:
        return False, det_exact, sub_info, ref_info
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return False, det_exact, sub_info, ref_info

    rw, rh = ref_rgba.size
    sub_cmp = (
        sub_rgba.resize((rw, rh), Image.Resampling.LANCZOS)
        if sub_rgba.size != (rw, rh)
        else sub_rgba
    )
    as_full = np.asarray(_composite_rgb(sub_cmp, (255, 255, 255, 255)), dtype=int)
    ar_full = np.asarray(_composite_rgb(ref_rgba, (255, 255, 255, 255)), dtype=int)
    bgs, bgr = as_full[0, 0], ar_full[0, 0]
    bg_diff = float(np.abs(bgs - bgr).max()) / 255.0
    if bg_diff > col_max:
        return False, det_exact, sub_info, ref_info
    ms_full = np.abs(as_full - bgs).sum(axis=2) > 24
    mr_full = np.abs(ar_full - bgr).sum(axis=2) > 24
    if mr_full.any() and not ms_full.any():
        return (
            False,
            f"submission PDF page 1 is blank while reference has {int(mr_full.sum())} foreground pixels",
            sub_info,
            ref_info,
        )
    if not (ms_full.any() or mr_full.any()):
        return True, f"both empty, bg_diff={bg_diff:.3f}", sub_info, ref_info

    h, w = mr_full.shape
    pad = min(max_shift, max(0, (h - 2) // 4), max(0, (w - 2) // 4))
    best_iou = 0.0
    best_cov = 0.0
    best_shift = (0, 0)
    best_col = 1.0
    for dy in range(-pad, pad + 1):
        for dx in range(-pad, pad + 1):
            ry0, ry1 = max(0, -dy), h - max(0, dy)
            rx0, rx1 = max(0, -dx), w - max(0, dx)
            sy0, sy1 = max(0, dy), h - max(0, -dy)
            sx0, sx1 = max(0, dx), w - max(0, -dx)
            mr = mr_full[ry0:ry1, rx0:rx1]
            ms = ms_full[sy0:sy1, sx0:sx1]
            union = mr | ms
            if not union.any():
                continue
            iou = float((mr & ms).sum()) / float(union.sum())
            if iou >= iou_min:
                as_s = as_full[sy0:sy1, sx0:sx1]
                ar_s = ar_full[ry0:ry1, rx0:rx1]
                col = float(np.abs(as_s - ar_s)[union].mean()) / 255.0
                if col <= col_max:
                    return (
                        True,
                        f"fg_iou={iou:.4f} at shift=({dx},{dy}), colour_diff={col:.3f}, bg_diff={bg_diff:.3f}",
                        sub_info,
                        ref_info,
                    )
            if iou > best_iou:
                best_iou = iou
                best_shift = (dx, dy)
            # Also evaluate 1px-dilated symmetric coverage for thin-stroke antialiasing differences
            mr_n = int(mr.sum())
            ms_n = int(ms.sum())
            if mr_n > 0 and ms_n > 0 and 0.5 <= (ms_n / mr_n) <= 2.0:
                mr_dil = _dilate_mask_1px(mr)
                ms_dil = _dilate_mask_1px(ms)
                cov_s = float((ms & mr_dil).sum()) / float(ms_n)
                cov_r = float((mr & ms_dil).sum()) / float(mr_n)
                cov = min(cov_s, cov_r)
                if cov > best_cov:
                    best_cov = cov
                    best_shift = (dx, dy)
                    mean_s = as_full[sy0:sy1, sx0:sx1][ms].mean(axis=0)
                    mean_r = ar_full[ry0:ry1, rx0:rx1][mr].mean(axis=0)
                    best_col = float(np.abs(mean_s - mean_r).mean()) / 255.0
    if best_cov >= 0.95 and best_col <= col_max:
        return (
            True,
            f"dilated_cov={best_cov:.4f} at shift={best_shift}, fg_colour_diff={best_col:.3f}, bg_diff={bg_diff:.3f}",
            sub_info,
            ref_info,
        )
    return (
        False,
        f"{det_exact}; best_shift={best_shift} fg_iou={best_iou:.4f} dilated_cov={best_cov:.4f}",
        sub_info,
        ref_info,
    )


def cmd_pdf(args: list[str]) -> None:
    infos: list[dict | None] = []
    datas: list[bytes | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, args[0], MAX_BINARY_READ)
        print(f"--- {name} {args[0]}: {info}")
        datas.append(data)
        if data is None:
            infos.append(None)
            continue
        try:
            p = subprocess.run(
                ["pdfinfo", "-"],
                input=data,
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"(pdfinfo unavailable: {e})")
            infos.append(None)
            continue
        out = p.stdout.decode(errors="replace")
        keep = [
            ln
            for ln in out.splitlines()
            if ln.split(":")[0]
            in (
                "Pages",
                "Page size",
                "Page rot",
                "PDF version",
                "Title",
                "Author",
                "Subject",
                "Keywords",
            )
        ]
        print("\n".join(keep) or "(pdfinfo could not read it)")
        infos.append(_parse_pdfinfo_summary(out) if p.returncode == 0 else None)
    sub_pdf, ref_pdf = infos[0], infos[1]
    if sub_pdf is None or ref_pdf is None:
        result(False, "(pages and page size)")
        return
    if sub_pdf["pages"] != ref_pdf["pages"]:
        result(False, f"(pages differ: {sub_pdf['pages']} vs {ref_pdf['pages']})")
        return
    sw, sh = sub_pdf["page_size"]
    rw, rh = ref_pdf["page_size"]
    if abs(sw - rw) > 0.5 or abs(sh - rh) > 0.5:
        print(f"PAGE SIZE: DIFFERENT ({sw:g}x{sh:g} pts vs {rw:g}x{rh:g} pts)")
        result(
            False,
            f"(page size differs: {sw:g}x{sh:g} pts vs {rw:g}x{rh:g} pts)",
        )
        return
    print(f"PAGE SIZE: SAME ({sw:g}x{sh:g} pts, {sub_pdf['pages']} page(s))")
    # Also rasterize page 1 and compare rendered content with +/-2px registration tolerance so
    # blank/wrong-artwork PDFs fail while 1-2px vector rendering shifts do not falsely fail.
    if datas[0] is not None and datas[1] is not None:
        png_sub, err_sub = _raster_pdf_first_page(datas[0])
        png_ref, err_ref = _raster_pdf_first_page(datas[1])
        if png_sub is not None and png_ref is not None:
            ok_p, detail_p, sub_info, ref_info = _compare_pdf_rasters(
                png_sub, png_ref, iou_min=0.90, col_max=0.08, size_tol=0.02
            )
            print(f"SUBMISSION page 1 {sub_info}")
            print(f"REFERENCE  page 1 {ref_info}")
            result(ok_p, f"(pages, page size, and rendered page 1: {detail_p})")
            return
        if png_ref is not None and png_sub is None:
            result(False, f"(submission PDF page 1 failed to render: {err_sub})")
            return
        if err_sub or err_ref:
            print(f"(page 1 render skipped: sub={err_sub!r}, ref={err_ref!r})")
    result(True, "(pages and page size)")


def _resolve_3mf_rels_target(z: zipfile.ZipFile) -> tuple[str | None, str | None]:
    """Validate 3MF OPC structure ([Content_Types].xml + _rels/.rels 3dmodel target); return (target_member, error)."""
    model_ct = "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
    names = set(z.namelist())
    if "[Content_Types].xml" not in names:
        return None, "missing required OPC part [Content_Types].xml"
    try:
        with z.open("[Content_Types].xml") as ctf:
            ct_txt = ctf.read(MAX_READ).decode("utf-8", errors="replace")
        ct_root = ET.fromstring(ct_txt)
    except (
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        zlib.error,
        EOFError,
        OSError,
        ET.ParseError,
    ) as e:
        return None, f"unreadable [Content_Types].xml: {e}"
    ct_root_tag = ct_root.tag.split("}", 1)[-1]
    if ct_root_tag != "Types":
        return (
            None,
            f"invalid [Content_Types].xml root <{ct_root_tag}> (expected <Types>)",
        )
    has_model_default = False
    override_model_parts: set[str] = set()
    for child in ct_root:
        clt = _ltag(child)
        ctype = (child.attrib.get("ContentType") or "").strip().lower()
        if ctype != model_ct:
            continue
        if clt == "default":
            ext_a = (child.attrib.get("Extension") or "").strip().lstrip(".").lower()
            if ext_a == "model":
                has_model_default = True
        elif clt == "override":
            raw_p = (child.attrib.get("PartName") or "").strip()
            if raw_p:
                norm_p = posixpath.normpath(raw_p.replace("\\", "/").lstrip("/"))
                if (
                    norm_p
                    and norm_p not in (".", "..")
                    and not norm_p.startswith("../")
                ):
                    override_model_parts.add(norm_p)
    if not has_model_default and not override_model_parts:
        return (
            None,
            f"[Content_Types].xml missing .model content type ({model_ct})",
        )
    if "_rels/.rels" not in names:
        return None, "missing required OPC part _rels/.rels"
    try:
        with z.open("_rels/.rels") as rf:
            rels_txt = rf.read(MAX_READ).decode("utf-8", errors="replace")
        root = ET.fromstring(rels_txt)
    except (
        zipfile.BadZipFile,
        KeyError,
        RuntimeError,
        zlib.error,
        EOFError,
        OSError,
        ET.ParseError,
    ) as e:
        return None, f"unreadable _rels/.rels: {e}"
    from urllib.parse import urlsplit

    rels_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    expected_root_tag = f"{{{rels_ns}}}Relationships"
    if root.tag != expected_root_tag:
        return (
            None,
            f"invalid _rels/.rels root <{root.tag}> (expected <{expected_root_tag}>)",
        )
    expected_rel_tag = f"{{{rels_ns}}}Relationship"

    def _is_3mf_model_rel_type(raw_val: str) -> bool:
        val = raw_val.strip()
        if not val or "?" in val or "#" in val:
            return False
        try:
            parsed = urlsplit(val)
            port = parsed.port
            host = parsed.hostname or ""
        except ValueError:
            return False
        return (
            parsed.scheme.lower() == "http"
            and host.lower() == "schemas.microsoft.com"
            and port is None
            and not parsed.username
            and not parsed.password
            and parsed.path == "/3dmanufacturing/2013/01/3dmodel"
        )

    targets: list[str] = []
    for el in root:
        if el.tag != expected_rel_tag:
            continue
        rtype = el.attrib.get("Type") or ""
        if not _is_3mf_model_rel_type(rtype):
            continue
        tmode = el.attrib.get("TargetMode")
        if tmode is not None and tmode.strip() != "Internal":
            return (
                None,
                f"3dmodel Relationship in _rels/.rels has non-Internal TargetMode {tmode!r}",
            )
        raw_t = (el.attrib.get("Target") or "").strip()
        if not raw_t:
            return None, "empty 3dmodel Target in _rels/.rels"
        norm_t = posixpath.normpath(raw_t.replace("\\", "/").lstrip("/"))
        if not norm_t or norm_t in (".", "..") or norm_t.startswith("../"):
            return None, f"invalid 3dmodel Target {raw_t!r} in _rels/.rels"
        if not norm_t.lower().endswith(".model"):
            return None, f"3dmodel Target {raw_t!r} in _rels/.rels is not a .model part"
        if norm_t not in names:
            return (
                None,
                f"broken _rels/.rels 3dmodel Target {raw_t!r} (part {norm_t!r} missing from archive)",
            )
        targets.append(norm_t)
    if not targets:
        return None, "missing 3dmodel relationship in _rels/.rels"
    target = targets[0]
    if not has_model_default and target not in override_model_parts:
        return (
            None,
            f"[Content_Types].xml missing content type ({model_ct}) for {target!r}",
        )
    return target, None


def cmd_zip(args: list[str]) -> None:
    rel, member, lines = args[0], args[1], int(args[2]) if len(args) > 2 else 12
    is_3mf_model = rel.lower().endswith(".3mf") and member.lower().endswith(".model")
    texts: list[str | None] = []
    models: list[dict | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, rel, MAX_BINARY_READ)
        print(f"--- {name} {rel}: {info}")
        if data is None:
            texts.append(None)
            models.append(None)
            continue
        info_3mf: dict | None = None
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                print("members: " + ", ".join(sorted(z.namelist())[:20]))
                target_member = member
                if is_3mf_model:
                    rels_target, rels_err = _resolve_3mf_rels_target(z)
                    if rels_err is not None:
                        print(f"(INVALID 3MF _rels/.rels: {rels_err})")
                        texts.append(None)
                        models.append({"ok": False, "error": rels_err})
                        continue
                    if rels_target is not None:
                        target_member = rels_target
                with z.open(target_member) as mf:
                    limit = MAX_ZIP_MEMBER_READ if is_3mf_model else MAX_READ
                    raw_txt = mf.read(limit).decode("utf-8", errors="replace")
                if is_3mf_model:
                    info_3mf = inspect_3mf_model(
                        raw_txt, zf=z, model_path=target_member
                    )
        except (
            zipfile.BadZipFile,
            KeyError,
            RuntimeError,
            zlib.error,
            EOFError,
            OSError,
        ) as e:
            print(f"(cannot read {member}: {type(e).__name__})")
            texts.append(None)
            models.append(None)
            continue
        if is_3mf_model and info_3mf is not None:
            models.append(info_3mf)
            if info_3mf["ok"]:
                bpart = (
                    f", bounds={_fmt_bounds(info_3mf['bounds'])}"
                    if info_3mf["bounds"] is not None
                    else ""
                )
                print(
                    f"unit: {info_3mf['unit']}, faces={info_3mf['faces']}, "
                    f"area={info_3mf['area']:.6g}, vol={abs(info_3mf['volume']):.6g}{bpart}"
                )
            else:
                print(f"unit: (INVALID 3MF model: {info_3mf['error']})")
            raw_txt = _normalise_3mf_excerpt(raw_txt)
        texts.append(raw_txt)
    if is_3mf_model:
        sub_m = models[0] if len(models) > 0 else None
        ref_m = models[1] if len(models) > 1 else None
        sub_u = sub_m["unit"] if sub_m and sub_m.get("ok") else None
        ref_u = ref_m["unit"] if ref_m and ref_m.get("ok") else None
        print(f"3MF units: submission={sub_u!r}, reference={ref_u!r}")
        for (name, *_), t in zip(SIDES, texts):
            print(
                f"--- {name} excerpt ({'no text' if t is None else f'{len(t.splitlines())} lines'})"
            )
            print(head(t or "", lines))
        if not sub_m or not ref_m or not sub_m.get("ok") or not ref_m.get("ok"):
            result(False, "(missing or invalid 3MF model XML)")
            return
        if sub_u != ref_u:
            result(False, f"(3MF unit differs: {sub_u!r} vs {ref_u!r})")
            return
        if (sub_m["faces"] > 0) != (ref_m["faces"] > 0):
            result(
                False,
                f"(3MF geometry empty mismatch: submission faces={sub_m['faces']} vs reference faces={ref_m['faces']})",
            )
            return
        if ref_m["faces"] > 0 and sub_m["bounds"] and ref_m["bounds"]:
            ok_g, gdetail = _meshes_match(sub_m, ref_m)
            result(ok_g, f"(3MF unit={sub_u!r}; {gdetail})")
            return
        result(True, f"(3MF unit={sub_u!r})")
        return
    compare_texts(texts, lines)


def cmd_grep(args: list[str]) -> None:
    needle, rel = args[0], args[1]
    found = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_side(name, root, rel)
        print(f"--- {name} {rel}: {info}")
        t = text_of(data) if data is not None else None
        hits = [
            f"{n}: {ln[:200]}"
            for n, ln in enumerate((t or "").splitlines(), 1)
            if needle in ln
        ]
        print("\n".join(hits[:20]) or "(no line contains it)")
        found.append(hits)
    result(found[0] == found[1] and bool(found[0]), "(matching lines)")


def _parse_ini_entries(text: str) -> list[tuple[str, str, str]]:
    """Parse Qt INI text into ordered (section, key, value) tuples preserving enclosing [section]."""
    section = ""
    entries: list[tuple[str, str, str]] = []
    for raw_ln in text.splitlines():
        s = raw_ln.strip()
        if not s or s.startswith((";", "#")):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip()
            continue
        if "=" in raw_ln:
            k, v = raw_ln.split("=", 1)
            entries.append((section, k.strip(), v.strip()))
    return entries


def _is_opaque_conf_entry(section: str, key: str, value: str) -> bool:
    fq = f"{section}/{key}".lower() if section else key.lower()
    return fq in OPAQUE_CONF_KEYS or value.startswith("@ByteArray(")


def _fmt_conf_entry(section: str, key: str, value: str) -> tuple[str, str]:
    """Return (display_line, compare_token) with enclosing [section] preserved."""
    prefix = f"[{section}] " if section else ""
    if _is_opaque_conf_entry(section, key, value):
        disp = f"{prefix}{key}=<present, {len(value)} chars>"
        cmp_tok = f"{prefix}{key}=<present>"
        return disp, cmp_tok
    val_disp = value if len(value) <= 200 else value[:200] + "..."
    return f"{prefix}{key}={val_disp}", f"{prefix}{key}={value}"


def cmd_conf(args: list[str]) -> None:
    needle = args[0] if args else ""
    needle_cf = needle.casefold()
    exact_section_key = "/" in needle
    found_cmp: list[list[str]] = []
    has_file = []
    valid_text = []
    any_opaque = False
    for name, _root, home, _disp in SIDES:
        data, info, _sha = read_side(name, home, CONF)
        print(f"--- {name} settings: {info}")
        has_file.append(data is not None)
        t: str | None = None
        if data is not None:
            if b"\0" in data:
                t = None
            else:
                try:
                    t = data.decode("utf-8")
                except UnicodeDecodeError:
                    t = None
        is_valid = t is not None
        valid_text.append(is_valid)
        if data is not None and not is_valid:
            print("(invalid/binary settings file)")
            found_cmp.append([])
            continue
        entries = _parse_ini_entries(t or "")
        disp_hits: list[str] = []
        cmp_hits: list[str] = []
        for sec, key, val in entries:
            fq = f"{sec}/{key}" if sec else key
            if exact_section_key:
                matched = fq.casefold() == needle_cf
            elif needle_cf:
                matched = (
                    needle_cf in fq.casefold() or needle_cf in f"{key}={val}".casefold()
                )
            else:
                matched = True
            if matched:
                if _is_opaque_conf_entry(sec, key, val):
                    any_opaque = True
                d_ln, c_tok = _fmt_conf_entry(sec, key, val)
                disp_hits.append(d_ln)
                cmp_hits.append(c_tok)
        disp_hits.sort()
        cmp_hits.sort()
        print("\n".join(disp_hits[:40]) or "(nothing)")
        found_cmp.append(cmp_hits)
    if not all(valid_text):
        if any(h and not v for h, v in zip(has_file, valid_text)):
            result(False, "(unreadable or non-text settings file)")
        else:
            result(False, "(missing settings file)")
    elif found_cmp[0] == found_cmp[1] and bool(found_cmp[0]):
        detail = (
            "(section/key present on both sides; serialized payload omitted)"
            if any_opaque
            else "(the listed lines)"
        )
        result(True, detail)
    elif needle_cf and not found_cmp[0] and not found_cmp[1]:
        result_status("EMPTY", "(no matching lines in either settings file)")
    else:
        result(False, "(the listed lines)")


def _mask_backup_name(fname: str) -> str:
    return BACKUP_ID_RE.sub(r"\1<ID>\3", fname)


def _backup_instance_name(side: str, fname: str) -> str:
    """Stable per-side anonymous identifier so update-in-place vs delete+recreate is observable across calls."""
    m = BACKUP_ID_RE.search(fname)
    if not m:
        return fname
    tag = hashlib.sha256(f"{side}:{m.group(2)}".encode()).hexdigest()[:8]
    return BACKUP_ID_RE.sub(rf"\1<ID:{tag}>\3", fname, count=1)


def _head_tail_excerpt(text: str, max_lines: int) -> str:
    """Return full text when <= max_lines, otherwise both head and tail so appended edits are always shown."""
    ls = text.splitlines()
    if len(ls) <= max_lines:
        return "\n".join(ls)
    n_head = max(1, max_lines // 2)
    n_tail = max(1, max_lines - n_head)
    omitted = len(ls) - n_head - n_tail
    return "\n".join(
        ls[:n_head] + [f"... ({omitted} middle line(s) omitted) ..."] + ls[-n_tail:]
    )


def cmd_backups(args: list[str]) -> None:
    """Inspect live unsaved-design backup files under ~/.local/share/OpenSCAD/backups on both sides."""
    lines = int(args[0]) if args else 30
    side_records: list[dict[str, list[tuple[str, bytes | None, str]]] | None] = []
    errors: list[str] = []
    for name, _root, home, _disp in SIDES:
        rows, err = list_side(name, home, BACKUPS_DIR)
        if rows is None:
            print(f"--- {name} backups ({BACKUPS_DIR}): 0 file(s)")
            if err == "missing":
                print("(no backups directory)")
                side_records.append({})
            else:
                print(f"(cannot list backups: {err})")
                errors.append(f"{name}: {err}")
                side_records.append(None)
            continue
        reg_files = [(e, k, sz) for e, k, sz in rows if k == "file"]
        bad_entries = [(e, k) for e, k, _ in rows if k != "file"]
        print(f"--- {name} backups ({BACKUPS_DIR}): {len(reg_files)} file(s)")
        if bad_entries:
            print(f"(unexpected non-file backup entries: {bad_entries})")
            errors.append(f"{name}: non-file backup entries")
            side_records.append(None)
            continue
        if not reg_files:
            print("(no backup files)")
            side_records.append({})
            continue
        grouped: dict[str, list[tuple[str, bytes | None, str]]] = (
            collections.defaultdict(list)
        )
        for entry, _k, sz in reg_files:
            masked = _mask_backup_name(entry)
            inst_name = _backup_instance_name(name, entry)
            data, info, sha = read_side(name, home, f"{BACKUPS_DIR}/{entry}")
            sha_tag = f"sha256={sha[:12]}, " if sha else ""
            print(f"file {sz:>10} {inst_name} ({sha_tag}{info})")
            if data is None:
                errors.append(f"{name}: cannot read {masked}: {info}")
            else:
                t = text_of(data)
                if t is not None:
                    print(_head_tail_excerpt(t, lines))
                else:
                    print("(binary/non-text backup file)")
                    errors.append(f"{name}: non-text backup {masked}")
            grouped[masked].append((entry, data, info))
        side_records.append(dict(grouped))
    if errors or side_records[0] is None or side_records[1] is None:
        result(False, f"(backup inspection failed: {'; '.join(errors)})")
        return
    sub_b, ref_b = side_records[0], side_records[1]
    if not sub_b and not ref_b:
        result(True, "(no backup files on either side)")
        return
    if sorted(sub_b.keys()) != sorted(ref_b.keys()):
        result(
            False,
            f"(backup file sets differ: {sorted(sub_b.keys())} vs {sorted(ref_b.keys())})",
        )
        return

    # Verify companion .scad/.json backup pairs share the same raw backup ID per design stem
    # whenever the reference's companion backups share an ID.
    def _stem_id_groups(
        side_map: dict[str, list[tuple[str, bytes | None, str]]],
    ) -> dict[str, set[str]]:
        by_stem: dict[str, set[str]] = collections.defaultdict(set)
        for items in side_map.values():
            for raw_entry, _, _ in items:
                m = BACKUP_ID_RE.search(raw_entry)
                if m:
                    stem = raw_entry[: m.start()]
                    by_stem[stem].add(m.group(2))
        return by_stem

    ref_ids = _stem_id_groups(ref_b)
    sub_ids = _stem_id_groups(sub_b)
    for stem, r_set in ref_ids.items():
        if len(r_set) == 1 and len(sub_ids.get(stem, set())) > 1:
            result(
                False,
                f"(companion backup files for {stem!r} do not share a matching backup ID)",
            )
            return
    for masked in sorted(ref_b.keys()):
        s_items, r_items = sub_b[masked], ref_b[masked]
        if len(s_items) != len(r_items):
            result(
                False,
                f"(backup count differs for {masked}: {len(s_items)} vs {len(r_items)})",
            )
            return
        ext = masked.rsplit(".", 1)[-1].lower() if "." in masked else ""
        if ext == "json":
            try:
                s_vals = [
                    json.loads(d.decode("utf-8"))
                    for _, d, _ in s_items
                    if d is not None
                ]
                r_vals = [
                    json.loads(d.decode("utf-8"))
                    for _, d, _ in r_items
                    if d is not None
                ]
            except (ValueError, UnicodeDecodeError) as e:
                result(False, f"(invalid JSON backup {masked}: {e})")
                return
            if len(s_vals) != len(r_vals) or not all(
                _json_strict_equal(sv, rv) for sv, rv in zip(s_vals, r_vals)
            ):
                result(False, f"(JSON backup content differs for {masked})")
                return
        else:
            s_txts = sorted(
                d.decode("utf-8", errors="replace")
                for _, d, _ in s_items
                if d is not None
            )
            r_txts = sorted(
                d.decode("utf-8", errors="replace")
                for _, d, _ in r_items
                if d is not None
            )
            if s_txts != r_txts:
                result(False, f"(backup text content differs for {masked})")
                if s_txts and r_txts:
                    print("\n".join(differences(s_txts[0], r_txts[0], 15)))
                return
    result(True, f"(matching live backup files: {', '.join(sorted(ref_b.keys()))})")


def count_live_app_procs(ps_output: str, sub_uid: int = SUB_UID) -> tuple[int, int]:
    """Count live, non-zombie application processes symmetrically on SUBMISSION and REFERENCE.

    Excludes dead/zombie processes (stat starting with 'Z' or 'X') on both sides and ignores
    unrelated desktop/session helper daemons owned by sub_uid (e.g. dbus-daemon, dbus-launch).
    """
    sub_count = 0
    ref_count = 0
    for raw_line in ps_output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 5:
            continue
        _pid_s, uid_s, stat_s, comm, cmdline = parts
        try:
            uid = int(uid_s)
        except ValueError:
            continue
        if not stat_s or stat_s[0] in ("Z", "X"):
            continue
        argv0 = cmdline.split(None, 1)[0]
        if uid == sub_uid:
            if (
                comm in SESSION_HELPER_COMMS
                or os.path.basename(argv0) in SESSION_HELPER_COMMS
            ):
                continue
            sub_count += 1
        elif argv0 == "/opt/gold/bin/openscad" or cmdline.startswith(
            "/opt/gold/bin/openscad "
        ):
            ref_count += 1
    return sub_count, ref_count


def cmd_procs(_: list[str]) -> None:
    ok, out, err = run_checked(["ps", "-eo", "pid=,uid=,stat=,comm=,args="])
    if not ok:
        for name, *_x in SIDES:
            print(f"--- {name}: (unavailable: {err})")
        result_status("UNAVAILABLE", f"(process query failed: {err})")
        return
    counts = list(count_live_app_procs(out, SUB_UID))
    for (name, *_x), n in zip(SIDES, counts):
        print(f"--- {name}: {n} process(es)")
    result(counts[0] == counts[1], "(process counts)")


COMMANDS = {
    "titles": (cmd_titles, 0, 0),
    "clip": (cmd_clip, 0, 1),
    "clip-raw": (cmd_clip_raw, 0, 1),
    "clip-num": (cmd_clip_num, 0, 1),
    "clip-tail": (cmd_clip_tail, 0, 1),
    "file": (cmd_file, 1, 2),
    "png": (cmd_png, 1, 1),
    "ls": (cmd_ls, 0, 1),
    "pdf": (cmd_pdf, 1, 1),
    "zip": (cmd_zip, 2, 3),
    "grep": (cmd_grep, 2, 2),
    "conf": (cmd_conf, 0, 1),
    "backups": (cmd_backups, 0, 1),
    "procs": (cmd_procs, 0, 0),
}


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
