"""Output masking, normalization, and comparison rules for Godot 4.8-stable grading."""
from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import wave
import zipfile
import zlib
from pathlib import Path

from .harness import NETNS, netns_works

COMPARE_UID = 10002
MAX_ZIP_MEMBER_BYTES = 128 * 1024 * 1024

# Lines that legitimately vary across runs or implementations (timings, host GPU strings, internal C++ source lines)
_TIMING_LINE = re.compile(
    r"^(?:Done recording movie at path:|"
    r"\d+ frames at \d+ FPS.*|"
    r"(?:CPU|GPU|Encoding) render time:.*|"
    r"OpenGL API .*|"
    r"Vulkan .*|"
    r"WARNING: Could not set V-Sync.*|"
    r"WARNING: Keeping screen on.*|"
    r"\s+at:\s+(?:set_use_vsync|screen_set_keep_on).*|"
    r"\s+at:\s+.*\((?!res://|user://)[^():]+:\d+\)\s*)$"
)
_NUM_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
_EXT_DECL_RE = re.compile(r'(?m)^(\[ext_resource\b[^\n]*?\bid=")([^"]+)"')
_SUB_DECL_RE = re.compile(r'(?m)^(\[sub_resource\b[^\n]*?\bid=")([^"]+)"')
_EXT_REF_RE = re.compile(r'(\bExtResource\(")([^"]+)"')
_SUB_REF_RE = re.compile(r'(\bSubResource\(")([^"]+)"')
_UNIQUE_ID_RE = re.compile(r"\bunique_id=(\d+)\b")
_UID_STR_RE = re.compile(r'\buid="uid://[a-z0-9]+"')
_BARE_UID_RE = re.compile(r"(?m)^uid://[a-z0-9]+$")
_OBJ_ID_RE = re.compile(r"<([A-Za-z0-9_]+)#\d+>")
_USAGE_RE = re.compile(r"(?m)^(Usage:\s+)\S+")


def normalize_tscn(text: str) -> str:
    """Normalize ext_resource and sub_resource IDs in separate namespaces, unique_id integers, and uid:// strings."""
    ext_map: dict[str, str] = {}
    sub_map: dict[str, str] = {}

    def _map_id(table: dict[str, str], prefix_tag: str, val: str) -> str:
        if val not in table:
            table[val] = f"{prefix_tag}{len(table)}"
        return table[val]

    def sub_ext(m: re.Match[str]) -> str:
        return f'{m.group(1)}{_map_id(ext_map, "EXT", m.group(2))}"'

    def sub_int(m: re.Match[str]) -> str:
        return f'{m.group(1)}{_map_id(sub_map, "SUB", m.group(2))}"'

    uid_map: dict[str, str] = {}

    def sub_uid(m: re.Match[str]) -> str:
        k = m.group(1)
        if k not in uid_map:
            uid_map[k] = str(len(uid_map) + 1)
        return f"unique_id={uid_map[k]}"

    str_uid_map: dict[str, str] = {}

    def sub_str_uid(m: re.Match[str]) -> str:
        k = m.group(0)
        if k not in str_uid_map:
            str_uid_map[k] = f'uid="uid://NORM{len(str_uid_map)}"'
        return str_uid_map[k]

    # Declarations first, then references within their respective resource namespaces
    text = _EXT_DECL_RE.sub(sub_ext, text)
    text = _SUB_DECL_RE.sub(sub_int, text)
    text = _EXT_REF_RE.sub(sub_ext, text)
    text = _SUB_REF_RE.sub(sub_int, text)
    text = _UNIQUE_ID_RE.sub(sub_uid, text)
    text = _UID_STR_RE.sub(sub_str_uid, text)
    text = _BARE_UID_RE.sub("uid://NORM", text)
    return text


def mask_terminal(text: str, work_dir: str = "", bin_path: str = "") -> str:
    """Mask transient paths, executable path, object instance IDs, C++ file:line lines, and movie-maker timings."""
    if bin_path:
        text = text.replace(bin_path, "godot")
    if work_dir:
        text = text.replace(work_dir, "/WORK")
    text = _USAGE_RE.sub(r"\1godot", text)
    text = _OBJ_ID_RE.sub(r"<\1#ID>", text)
    lines = []
    for line in text.splitlines():
        if _TIMING_LINE.match(line):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def compare_text(gold: str, sub: str, *, rel_tol: float = 1e-5, abs_tol: float = 1e-9,
                 tscn: bool = False) -> bool:
    """Compare text line-by-line, allowing numeric agreement within (rel_tol, abs_tol)."""
    if tscn:
        gold = normalize_tscn(gold)
        sub = normalize_tscn(sub)
    if gold == sub:
        return True
    glines, slines = gold.splitlines(), sub.splitlines()
    if len(glines) != len(slines):
        return False
    for g, s in zip(glines, slines):
        if g == s:
            continue
        if _NUM_RE.sub("<N>", g) != _NUM_RE.sub("<N>", s):
            return False
        gnums = [float(x) for x in _NUM_RE.findall(g)]
        snums = [float(x) for x in _NUM_RE.findall(s)]
        if len(gnums) != len(snums):
            return False
        for a, b in zip(gnums, snums):
            if math.isnan(a) or math.isnan(b):
                return False
            if not math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol):
                return False
    return True


def compare_wav(gold_path: Path, sub_path: Path, *, max_rms_err: float = 0.015) -> bool:
    """Compare two uncompressed PCM WAV files (exact format + frame count, normalized RMS error)."""
    try:
        with wave.open(str(gold_path), "rb") as wg, wave.open(str(sub_path), "rb") as ws:
            if wg.getnchannels() != ws.getnchannels():
                return False
            if wg.getsampwidth() != ws.getsampwidth():
                return False
            if wg.getframerate() != ws.getframerate():
                return False
            if wg.getnframes() != ws.getnframes():
                return False
            sw = wg.getsampwidth()
            bg = wg.readframes(wg.getnframes())
            bs = ws.readframes(ws.getnframes())
    except (OSError, wave.Error, EOFError):
        return False
    if len(bg) != len(bs):
        return False
    if bg == bs:
        return True
    if sw == 2:
        fmt = f"<{len(bg) // 2}h"
        scale = 32768.0
    elif sw == 1:
        fmt = f"<{len(bg)}B"
        scale = 128.0
    elif sw == 4:
        fmt = f"<{len(bg) // 4}i"
        scale = 2147483648.0
    else:
        return False
    try:
        ag = struct.unpack(fmt, bg)
        as_ = struct.unpack(fmt, bs)
    except struct.error:
        return False
    if not ag:
        return True
    sq = sum(((x - y) / scale) ** 2 for x, y in zip(ag, as_))
    rms = math.sqrt(sq / len(ag))
    return rms <= max_rms_err


def compare_png(gold_path: Path, sub_path: Path, *, max_bad_frac: float = 0.002, fuzz_pct: int = 2) -> bool:
    """Compare two PNGs of identical size using ImageMagick as uid 10002 with clean env and netns isolation."""
    try:
        if gold_path.read_bytes() == sub_path.read_bytes():
            return True
    except OSError:
        return False
    as_root = os.geteuid() == 0
    who = {"user": COMPARE_UID, "group": COMPARE_UID, "extra_groups": []} if as_root else {}
    prefix = NETNS if (as_root and netns_works(COMPARE_UID)) else []
    clean_env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    identify_bin = shutil.which("identify") or "/usr/bin/identify"
    compare_bin = shutil.which("compare") or "/usr/bin/compare"
    stage = Path(tempfile.mkdtemp(prefix="pngcmp-"))
    try:
        gp = stage / "gold.png"
        sp = stage / "sub.png"
        shutil.copyfile(gold_path, gp)
        shutil.copyfile(sub_path, sp)
        if as_root:
            os.chmod(stage, 0o700)
            os.chown(stage, COMPARE_UID, COMPARE_UID)
            for p in (gp, sp):
                os.chmod(p, 0o600)
                os.chown(p, COMPARE_UID, COMPARE_UID)
        id_g = subprocess.run(
            [*prefix, identify_bin, "-format", "%w %h", f"png:{gp}"],
            capture_output=True, text=True, env=clean_env, timeout=30, check=False, **who,
        )
        id_s = subprocess.run(
            [*prefix, identify_bin, "-format", "%w %h", f"png:{sp}"],
            capture_output=True, text=True, env=clean_env, timeout=30, check=False, **who,
        )
        if id_g.returncode != 0 or id_s.returncode != 0 or id_g.stdout.strip() != id_s.stdout.strip():
            return False
        w, h = map(int, id_g.stdout.strip().split())
        if w <= 0 or h <= 0:
            return False
        cmp_r = subprocess.run(
            [*prefix, compare_bin, "-metric", "AE", "-fuzz", f"{fuzz_pct}%", f"png:{gp}", f"png:{sp}", "null:"],
            capture_output=True, text=True, env=clean_env, timeout=30, check=False, **who,
        )
        ae_str = cmp_r.stderr.strip().split()[0] if cmp_r.stderr.strip() else ""
        ae = float(ae_str)
        return (ae / (w * h)) <= max_bad_frac
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def compare_pck(gold_path: Path, sub_path: Path) -> bool:
    """Compare two Godot GDPC (.pck v2/v3/v4) archives by header/flags, bounds, MD5 integrity, and member contents."""
    try:
        bg, bs = gold_path.read_bytes(), sub_path.read_bytes()
    except OSError:
        return False
    if bg == bs:
        return True

    def parse_pck(b: bytes) -> tuple[int, dict[str, tuple[int, int, str]]] | None:
        if len(b) < 32 or b[:4] != b"GDPC":
            return None
        fmt_ver, maj, min_, _pat = struct.unpack_from("<4I", b, 4)
        # Match Godot 4.8-stable PackSourcePCK::try_open_pack (core/io/file_access_pack.cpp)
        if fmt_ver not in (2, 3, 4):
            return None
        if maj > 4 or (maj == 4 and min_ > 8):
            return None
        if fmt_ver in (3, 4):
            if len(b) < 40:
                return None
            pack_flags, file_base, dir_off = struct.unpack_from("<IQQ", b, 20)
            off = dir_off
        else:
            if len(b) < 96:
                return None
            pack_flags, file_base = struct.unpack_from("<IQ", b, 20)
            off = 96
        # Unknown flags or encrypted/sparse directories cannot be semantically unpacked without key/bundle
        if pack_flags & ~0x7 or (pack_flags & 0x1) or (pack_flags & 0x4):
            return None
        if file_base > len(b) or off + 4 > len(b):
            return None
        file_count = struct.unpack_from("<I", b, off)[0]
        off += 4
        entries: dict[str, tuple[int, int, str]] = {}
        for _ in range(file_count):
            if off + 4 > len(b):
                return None
            plen = struct.unpack_from("<I", b, off)[0]
            off += 4
            entry_tail = 16 + 16 + 4
            if plen > 65536 or off + plen + entry_tail > len(b):
                return None
            name = b[off : off + plen].rstrip(b"\0").decode("utf-8", errors="replace")
            off += plen
            foff, fsize = struct.unpack_from("<QQ", b, off)
            md5_stored = b[off + 16 : off + 32]
            eflags = struct.unpack_from("<I", b, off + 32)[0]
            off += entry_tail
            if eflags & 0x1:  # PACK_FILE_ENCRYPTED
                return None
            start = file_base + foff
            end = start + fsize
            if start < 0 or end > len(b):
                return None
            payload = b[start:end]
            if hashlib.md5(payload).digest() != md5_stored:
                return None
            entries[name] = (fsize, eflags, hashlib.sha256(payload).hexdigest())
        return pack_flags & 0x5, entries

    eg, es = parse_pck(bg), parse_pck(bs)
    if eg is None or es is None:
        return False
    return eg == es


def compare_zip(gold_path: Path, sub_path: Path) -> bool:
    """Compare two ZIP archives member-by-member (names, sizes, and uncompressed contents, ignoring timestamps)."""
    try:
        with zipfile.ZipFile(gold_path, "r") as zg, zipfile.ZipFile(sub_path, "r") as zs:
            names_g = sorted(zg.namelist())
            names_s = sorted(zs.namelist())
            if names_g != names_s:
                return False
            for n in names_g:
                ig, is_ = zg.getinfo(n), zs.getinfo(n)
                if ig.file_size != is_.file_size or is_.file_size > MAX_ZIP_MEMBER_BYTES:
                    return False
                if zg.read(n) != zs.read(n):
                    return False
            return True
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, ValueError):
        return False


def compare_file(
    gold_path: Path,
    sub_path: Path,
    work_gold: str = "",
    work_sub: str = "",
    *,
    rel_tol: float = 1e-5,
    abs_tol: float = 1e-9,
) -> bool:
    """Dispatch comparison by file suffix."""
    if not gold_path.is_file() or not sub_path.is_file():
        return False
    suf = gold_path.suffix.lower()
    if suf == ".png":
        return compare_png(gold_path, sub_path)
    if suf == ".wav":
        return compare_wav(gold_path, sub_path)
    if suf == ".pck":
        return compare_pck(gold_path, sub_path)
    if suf == ".zip":
        return compare_zip(gold_path, sub_path)
    if suf in (".tscn", ".tres", ".import", ".uid"):
        return compare_text(
            gold_path.read_text(errors="replace"),
            sub_path.read_text(errors="replace"),
            rel_tol=rel_tol,
            abs_tol=abs_tol,
            tscn=True,
        )
    if suf in (".txt", ".xml", ".json", ".cfg", ".csv", ".gd", ".h"):
        return compare_text(
            mask_terminal(gold_path.read_text(errors="replace"), work_gold),
            mask_terminal(sub_path.read_text(errors="replace"), work_sub),
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
    return gold_path.read_bytes() == sub_path.read_bytes()
