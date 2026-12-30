#!/usr/bin/env python3
"""Safe text file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular UTF-8 text file inside /cua/sub and /cua/ref without following symlinks,
rejects binary files, compares them with format-appropriate rules (exact for .gd, normalized
for .tscn/.tres, resolved main_scene UID for project.godot), and emits explicit structured
summaries (animation length, audio bus layout, main scene target) before any preview truncation.
"""
from __future__ import annotations

import os
import re
import stat
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, "/tests")
from verifier.compare import compare_text, normalize_tscn

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
MAX_BYTES = 128 * 1024
_UID_MAIN_RE = re.compile(r'(?m)^(run/main_scene=")([^"]+)"')
_SCENE_UID_RE = re.compile(r'\[gd_scene\b[^\n]*\buid="(uid://[a-z0-9]+)"')
_ANIM_SEC_RE = re.compile(r'(?ms)^\[sub_resource\b[^\n]*type="Animation"[^\n]*\]\n(.*?)(?=^\[|\Z)')
_LEN_LINE_RE = re.compile(r"(?m)^length\s*=\s*([+-]?\d+(?:\.\d+)?)\s*$")
_BUS_NAME_RE = re.compile(r'(?m)^bus/(\d+)/name\s*=\s*&?"([^"]*)"')
_BUS_EFF_EN_RE = re.compile(r"(?m)^bus/(\d+)/effect/(\d+)/enabled\s*=\s*(true|false)")
_EFF_SUB_RE = re.compile(r'(?m)^\[sub_resource\b[^\n]*type="(AudioEffect[^"]*)"[^\n]*\]')


def _read_safe(root: Path, rel: str) -> tuple[str | None, str | None]:
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None, "invalid path"
    parts = Path(rel).parts
    if not parts:
        return None, "invalid path"
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        if st.st_size > MAX_BYTES:
            return None, "file too large"
        chunks: list[bytes] = []
        total = 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            total += len(b)
            if total > MAX_BYTES:
                return None, "file too large"
            chunks.append(b)
        raw = b"".join(chunks)
        if b"\x00" in raw:
            return None, "binary file not supported by text inspector"
        return raw.decode("utf-8", errors="replace"), None
    except OSError as e:
        if e.errno == 40:  # ELOOP (symlink)
            return None, "refused: symlink"
        return None, f"cannot open: {e.strerror}"
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _resolve_main_scene(root: Path, rel: str, proj_txt: str) -> tuple[str | None, str]:
    """Resolve run/main_scene (path or uid://) against sibling .tscn headers; return (resolved_path, normalized_txt)."""
    m = _UID_MAIN_RE.search(proj_txt)
    if not m:
        return None, proj_txt
    val = m.group(2)
    if not val.startswith("uid://"):
        return val, proj_txt
    proj_dir = Path(rel).parent
    resolved: str | None = None
    try:
        for cand in sorted((root / proj_dir).glob("*.tscn")):
            if cand.is_symlink() or not cand.is_file():
                continue
            hdr_txt, err = _read_safe(root, str(proj_dir / cand.name))
            if err is None and hdr_txt:
                um = _SCENE_UID_RE.search(hdr_txt)
                if um and um.group(1) == val:
                    resolved = f"res://{cand.name}"
                    break
    except OSError:
        pass
    if resolved is not None:
        norm = _UID_MAIN_RE.sub(lambda mm: f'{mm.group(1)}{resolved}"', proj_txt)
        return resolved, norm
    return f"UNRESOLVED({val})", proj_txt


def _extract_anim_lengths(txt: str) -> list[str]:
    out: list[str] = []
    for m in _ANIM_SEC_RE.finditer(txt):
        lm = _LEN_LINE_RE.search(m.group(1))
        if lm:
            out.append(lm.group(1))
    return out


def _decimal_list_equal(a: list[str], b: list[str]) -> bool:
    if len(a) != len(b) or not a:
        return False
    try:
        return all(Decimal(x) == Decimal(y) for x, y in zip(a, b))
    except InvalidOperation:
        return False


def _summarize_bus_layout(txt: str) -> str:
    buses = [f"{idx}:{name}" for idx, name in _BUS_NAME_RE.findall(txt)]
    effs = _EFF_SUB_RE.findall(txt)
    ens = [f"bus{b}.eff{e}={en}" for b, e, en in _BUS_EFF_EN_RE.findall(txt)]
    return f"buses={buses} effects={effs} enabled={ens}"


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    rel = sys.argv[1]
    sub_txt, sub_err = _read_safe(SUB_ROOT, rel)
    ref_txt, ref_err = _read_safe(REF_ROOT, rel)
    print(f"FILE: {rel}")
    if ref_err is not None:
        print(f"REF_ERROR: {ref_err}")
    if sub_err is not None:
        print(f"SUB_ERROR: {sub_err}")
    if ref_err is not None or sub_err is not None:
        print("MATCH: MISSING_OR_UNREADABLE")
    if sub_txt is not None and ref_txt is not None:
        is_tscn = rel.endswith((".tscn", ".tres"))
        is_gd = rel.endswith(".gd")
        is_proj = Path(rel).name == "project.godot"
        ref_cmp, sub_cmp = ref_txt, sub_txt
        if is_proj:
            ref_ms, ref_cmp = _resolve_main_scene(REF_ROOT, rel, ref_txt)
            sub_ms, sub_cmp = _resolve_main_scene(SUB_ROOT, rel, sub_txt)
            if ref_ms is not None or sub_ms is not None:
                print(f"MAIN_SCENE_RESOLVED_REF: {ref_ms}")
                print(f"MAIN_SCENE_RESOLVED_SUB: {sub_ms}")
        if is_tscn and _ANIM_SEC_RE.search(ref_txt):
            rl = _extract_anim_lengths(ref_txt)
            sl = _extract_anim_lengths(sub_txt)
            print(f"ANIM_LENGTH_REF: {rl}")
            print(f"ANIM_LENGTH_SUB: {sl}")
            print(f"ANIM_LENGTH_EXACT_MATCH: {_decimal_list_equal(rl, sl)}")
        if rel.endswith("default_bus_layout.tres"):
            print(f"BUS_LAYOUT_REF: {_summarize_bus_layout(ref_txt)}")
            print(f"BUS_LAYOUT_SUB: {_summarize_bus_layout(sub_txt)}")
        ref_empty = not ref_txt.strip()
        sub_empty = not sub_txt.strip()
        if ref_empty and sub_empty:
            print("MATCH: BOTH_EMPTY")
        elif ref_empty or sub_empty:
            print(f"MATCH: DIFFERENT (ref_empty={ref_empty}, sub_empty={sub_empty})")
        else:
            same = compare_text(ref_cmp, sub_cmp, tscn=is_tscn, exact=is_gd)
            print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")
        ref_view = normalize_tscn(ref_cmp) if is_tscn else ref_cmp
        sub_view = normalize_tscn(sub_cmp) if is_tscn else sub_cmp
        print("--- REFERENCE ---")
        print(ref_view[:1600])
        if len(ref_view) > 1600:
            print(f"[truncated: shown 1600 of {len(ref_view)} chars]")
        print("--- SUBMISSION ---")
        print(sub_view[:1600])
        if len(sub_view) > 1600:
            print(f"[truncated: shown 1600 of {len(sub_view)} chars]")
    elif ref_txt is not None:
        print("--- REFERENCE ---")
        print(ref_txt[:1600])
        if len(ref_txt) > 1600:
            print(f"[truncated: shown 1600 of {len(ref_txt)} chars]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
