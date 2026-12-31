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
import xml.etree.ElementTree as ET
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
    r"WARNING: Running as root.*|"
    r"\s+at:\s+(?:set_use_vsync|screen_set_keep_on).*|"
    r"\s+at:\s+.*\((?!res://|user://)[^():]+:\d+\)\s*)$"
)
_NUM_RE = re.compile(r"(?<![A-Za-z_])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?(?![A-Za-z_])")
_INT_TOK_RE = re.compile(r"^[+-]?\d+$")
_QUOTED_SPLIT_RE = re.compile(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')')
_PROP_START_RE = re.compile(r"^\s*([A-Za-z0-9_./:-]+)\s*=\s*(.*)$")
_EXT_DECL_RE = re.compile(r'(?m)^(\[ext_resource\b[^\n]*?\bid=")([^"]+)"')
_SUB_DECL_RE = re.compile(r'(?m)^(\[sub_resource\b[^\n]*?\bid=")([^"]+)"')
_EXT_REF_RE = re.compile(r'(\bExtResource\(")([^"]+)"')
_SUB_REF_RE = re.compile(r'(\bSubResource\(")([^"]+)"')
_NODE_HEADER_RE = re.compile(r"(?m)^\[node\b[^\n]*\]$")
_RES_HEADER_RE = re.compile(r"(?m)^\[(?:gd_scene|gd_resource|ext_resource|sub_resource)\b[^\n]*\]$")
_REMAP_UID_RE = re.compile(r'(?m)^(uid\s*=\s*")uid://[a-z0-9]+(")$')
_IMPORTED_URI_RE = re.compile(r'res://\.godot/imported/([^"\s\]]+)(\.[A-Za-z0-9_]+)')
_UNIQUE_ID_RE = re.compile(r"\bunique_id=(\d+)\b")
_UID_STR_RE = re.compile(r'\buid="uid://[a-z0-9]+"')
_BARE_UID_RE = re.compile(r"(?m)^uid://[a-z0-9]+$")
_OBJ_ID_RE = re.compile(r"<([A-Za-z0-9_]+)#\d+>")
_USAGE_RE = re.compile(r"(?m)^(Usage:\s+)\S+")


def _bracket_balance(line: str, state: list[object]) -> None:
    """Update [depth, in_quote] across a Godot text-resource property line."""
    depth = int(state[0])
    in_quote = state[1]
    escaped = False
    for ch in line:
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch in ('"', "'"):
                in_quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
    state[0] = depth
    state[1] = in_quote


def _canonicalize_value_ws(val: str) -> str:
    """Canonicalize insignificant grammatical whitespace (including line breaks) outside quoted literals."""
    parts = _QUOTED_SPLIT_RE.split(val)
    for i in range(0, len(parts), 2):
        seg = parts[i]
        seg = re.sub(r"[ \t\r\n]*([,:])[ \t\r\n]*", r"\1 ", seg)
        seg = re.sub(r"([(\[{])[ \t\r\n]+", r"\1", seg)
        seg = re.sub(r"[ \t\r\n]+([)\]}])", r"\1", seg)
        seg = re.sub(r"[ \t\r\n]+", " ", seg)
        parts[i] = seg
    return "".join(parts).strip()


def _parse_resource_sections(text: str) -> list[tuple[str | None, list[str]]]:
    """Parse a Godot .tscn/.tres/.import file into (header, sorted-property-body-lines) sections."""
    raw_sections: list[tuple[str | None, list[str]]] = []
    cur_header: str | None = None
    cur_body: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and "=" not in stripped.split(" ", 1)[0]:
            if cur_header is not None or cur_body:
                raw_sections.append((cur_header, cur_body))
            cur_header = stripped
            cur_body = []
        else:
            cur_body.append(raw_line.rstrip())
    if cur_header is not None or cur_body:
        raw_sections.append((cur_header, cur_body))

    parsed: list[tuple[str | None, list[str]]] = []
    for header, body in raw_sections:
        props: list[tuple[str, str]] = []
        misc: list[str] = []
        idx = 0
        while idx < len(body):
            line = body[idx]
            if not line.strip():
                idx += 1
                continue
            m = _PROP_START_RE.match(line)
            if m is None:
                misc.append(line)
                idx += 1
                continue
            key = m.group(1)
            val_first = m.group(2)
            # Canonicalize insignificant spaces around '=' and inside value containers while preserving quoted literals
            val_chunks = [val_first]
            state: list[object] = [0, None]
            _bracket_balance(val_first, state)
            idx += 1
            while idx < len(body) and (int(state[0]) > 0 or state[1] is not None):
                val_chunks.append(body[idx])
                _bracket_balance(body[idx], state)
                idx += 1
            norm_val = _canonicalize_value_ws("\n".join(val_chunks))
            block = f"{key} = {norm_val}" if norm_val else f"{key} ="
            props.append((key, block))
        # Stable sort by property key ONLY so duplicate assignments to the same key retain their effective order
        props.sort(key=lambda kv: kv[0])
        parsed.append((header, [block for _, block in props] + misc))
    return parsed


def _format_resource_sections(sections: list[tuple[str | None, list[str]]]) -> str:
    out_lines: list[str] = []
    for header, body in sections:
        if header is not None:
            if out_lines:
                out_lines.append("")
            out_lines.append(header)
        out_lines.extend(body)
    return "\n".join(out_lines)


def _canonicalize_resource_sections(text: str) -> str:
    """Sort order-independent key = value property assignments within each section while preserving section order."""
    return _format_resource_sections(_parse_resource_sections(text))


def normalize_tscn(text: str) -> str:
    """Normalize .tscn/.tres/.import property order, independent ext/sub declaration order, IDs, and header UIDs."""
    sections = _parse_resource_sections(text)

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

    imp_uri_map: dict[str, str] = {}

    def sub_imp_uri(m: re.Match[str]) -> str:
        full = m.group(0)
        ext = m.group(2).lower()
        if full not in imp_uri_map:
            imp_uri_map[full] = f"res://.godot/imported/IMPORTED_{len(imp_uri_map)}{ext}"
        return imp_uri_map[full]

    def _canonicalize_section_header(hdr: str) -> tuple[str, bool]:
        if not (hdr.startswith("[") and hdr.endswith("]")):
            return hdr, True
        inner = hdr[1:-1].strip()
        if not inner:
            return hdr, False
        sp = inner.find(" ")
        if sp == -1:
            return f"[{inner}]", True
        tag = inner[:sp]
        rest = inner[sp + 1 :].strip()
        if not rest:
            return f"[{tag}]", True
        attrs: list[tuple[str, str]] = []
        seen_keys: set[str] = set()
        i = 0
        n = len(rest)
        while i < n:
            while i < n and rest[i].isspace():
                i += 1
            if i >= n:
                break
            k_start = i
            while i < n and not rest[i].isspace() and rest[i] != "=":
                i += 1
            key = rest[k_start:i]
            if not key:
                return hdr, False
            while i < n and rest[i].isspace():
                i += 1
            if i >= n or rest[i] != "=":
                return hdr, False
            i += 1
            while i < n and rest[i].isspace():
                i += 1
            v_start = i
            depth = 0
            in_q: str | None = None
            esc = False
            while i < n:
                ch = rest[i]
                if in_q is not None:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == in_q:
                        in_q = None
                else:
                    if ch in ('"', "'"):
                        in_q = ch
                    elif ch in "([{":
                        depth += 1
                    elif ch in ")]}":
                        depth = max(0, depth - 1)
                    elif ch.isspace() and depth == 0:
                        break
                i += 1
            val = rest[v_start:i]
            if not val or depth != 0 or in_q is not None or key in seen_keys:
                return hdr, False
            seen_keys.add(key)
            attrs.append((key, val))
        attrs.sort(key=lambda kv: kv[0])
        return f"[{tag} " + " ".join(f"{k}={v}" for k, v in attrs) + "]", True

    def _norm_header_node_uid(hdr: str | None) -> tuple[str | None, bool]:
        if hdr is None:
            return None, True
        hdr, ok = _canonicalize_section_header(hdr)
        if not ok:
            return hdr, False
        if hdr.startswith("[node "):
            parts = _QUOTED_SPLIT_RE.split(hdr)
            for i in range(0, len(parts), 2):
                parts[i] = _UNIQUE_ID_RE.sub(sub_uid, parts[i])
            return "".join(parts), True
        return hdr, True

    # Separate header/declarations from body sections while preserving exact order of [node]/[resource]/[connection]
    leading: list[tuple[str | None, list[str]]] = []
    ext_decls: list[tuple[str, str, list[str]]] = []
    sub_decls: list[tuple[str, str, list[str]]] = []
    body_sections: list[tuple[str | None, list[str]]] = []
    ext_by_id: dict[str, tuple[str, list[str]]] = {}
    sub_by_id: dict[str, tuple[str, list[str]]] = {}
    invalid_layout = False

    for raw_hdr, body in sections:
        hdr, hdr_ok = _norm_header_node_uid(raw_hdr)
        if not hdr_ok:
            invalid_layout = True
        norm_body = [
            _REMAP_UID_RE.sub(r"\1uid://NORM_REMAP\2", _BARE_UID_RE.sub("uid://NORM", ln))
            for ln in body
        ]
        if hdr in ("[remap]", "[deps]"):
            norm_body = [_IMPORTED_URI_RE.sub(sub_imp_uri, ln) for ln in norm_body]
        if hdr is not None and hdr.startswith("[ext_resource "):
            if body_sections:
                # Late [ext_resource] after [node]/[resource] is invalid in Godot; preserve raw order
                invalid_layout = True
                body_sections.append((hdr, norm_body))
                continue
            m = _EXT_DECL_RE.match(hdr)
            if m:
                eid = m.group(2)
                if eid in ext_by_id:
                    invalid_layout = True
                ext_by_id[eid] = (hdr, norm_body)
                ext_decls.append((eid, hdr, norm_body))
                continue
        if hdr is not None and hdr.startswith("[sub_resource "):
            if body_sections:
                # Late [sub_resource] after [node]/[resource] is invalid in Godot; preserve raw order
                invalid_layout = True
                body_sections.append((hdr, norm_body))
                continue
            m = _SUB_DECL_RE.match(hdr)
            if m:
                sid = m.group(2)
                if sid in sub_by_id:
                    invalid_layout = True
                # Reject forward references between sub_resources (invalid in Godot .tscn/.tres)
                for sm in _SUB_REF_RE.finditer("\n".join(norm_body)):
                    if sm.group(2) not in sub_by_id:
                        invalid_layout = True
                sub_by_id[sid] = (hdr, norm_body)
                sub_decls.append((sid, hdr, norm_body))
                continue
        if hdr is not None and hdr.startswith(("[gd_scene", "[gd_resource")) and not body_sections and not ext_decls and not sub_decls:
            leading.append((hdr, norm_body))
        else:
            body_sections.append((hdr, norm_body))

    # Build canonical ID order by traversing references from ordered body sections (DFS into sub_resources)
    ext_order: list[str] = []
    sub_order: list[str] = []
    ext_seen: set[str] = set()
    sub_seen: set[str] = set()

    def _visit_text(blob: str) -> None:
        for em in _EXT_REF_RE.finditer(blob):
            eid = em.group(2)
            if eid in ext_by_id and eid not in ext_seen:
                ext_seen.add(eid)
                ext_order.append(eid)
        for sm in _SUB_REF_RE.finditer(blob):
            sid = sm.group(2)
            if sid in sub_by_id and sid not in sub_seen:
                sub_seen.add(sid)
                shdr, sbody = sub_by_id[sid]
                _visit_text(shdr + "\n" + "\n".join(sbody))
                # Post-order: emit dependencies before dependents (matching valid Godot topological order)
                sub_order.append(sid)

    if not invalid_layout:
        for hdr, body in body_sections:
            _visit_text((hdr or "") + "\n" + "\n".join(body))
        # Deterministic tie-break for any unreferenced declarations (masking raw id and uid)
        unref_ext = [
            (eid, _UID_STR_RE.sub('uid="_"', _EXT_DECL_RE.sub(r'\1_"', hdr)) + "\n" + "\n".join(body))
            for eid, hdr, body in ext_decls
            if eid not in ext_seen
        ]
        unref_ext.sort(key=lambda item: item[1])
        ext_order.extend(eid for eid, _ in unref_ext)

        unref_sub = [
            (sid, _UID_STR_RE.sub('uid="_"', _SUB_DECL_RE.sub(r'\1_"', hdr)) + "\n" + "\n".join(body))
            for sid, hdr, body in sub_decls
            if sid not in sub_seen
        ]
        unref_sub.sort(key=lambda item: item[1])
        sub_order.extend(sid for sid, _ in unref_sub)
    else:
        ext_order = [eid for eid, _, _ in ext_decls]
        sub_order = [sid for sid, _, _ in sub_decls]

    ext_map = {eid: f"EXT{i}" for i, eid in enumerate(ext_order)}
    sub_map = {sid: f"SUB{i}" for i, sid in enumerate(sub_order)}

    def _remap_refs(s: str) -> str:
        # Keep unresolved references explicitly distinct so dangling ExtResource("EXT0") cannot collide with canonical EXT0
        s = _EXT_REF_RE.sub(
            lambda m: f'{m.group(1)}{ext_map[m.group(2)]}"'
            if m.group(2) in ext_map
            else f'{m.group(1)}UNRESOLVED:{m.group(2)}"',
            s,
        )
        s = _SUB_REF_RE.sub(
            lambda m: f'{m.group(1)}{sub_map[m.group(2)]}"'
            if m.group(2) in sub_map
            else f'{m.group(1)}UNRESOLVED:{m.group(2)}"',
            s,
        )
        return s

    rebuilt: list[tuple[str | None, list[str]]] = []
    for hdr, body in leading:
        rebuilt.append((hdr, [_remap_refs(ln) for ln in body]))
    if not invalid_layout:
        for eid in ext_order:
            hdr, body = ext_by_id[eid]
            nhdr = _EXT_DECL_RE.sub(lambda m: f'{m.group(1)}{ext_map[m.group(2)]}"', hdr)
            rebuilt.append((nhdr, [_remap_refs(ln) for ln in body]))
        for sid in sub_order:
            hdr, body = sub_by_id[sid]
            nhdr = _SUB_DECL_RE.sub(lambda m: f'{m.group(1)}{sub_map[m.group(2)]}"', hdr)
            rebuilt.append((nhdr, [_remap_refs(ln) for ln in body]))
    else:
        for eid, hdr, body in ext_decls:
            rebuilt.append((_EXT_DECL_RE.sub(lambda m: f'{m.group(1)}{ext_map[m.group(2)]}"', hdr), [_remap_refs(ln) for ln in body]))
        for sid, hdr, body in sub_decls:
            rebuilt.append((_SUB_DECL_RE.sub(lambda m: f'{m.group(1)}{sub_map[m.group(2)]}"', hdr), [_remap_refs(ln) for ln in body]))
    for hdr, body in body_sections:
        rebuilt.append((_remap_refs(hdr) if hdr is not None else None, [_remap_refs(ln) for ln in body]))

    # Normalize header uid="uid://..." tokens AFTER canonical ordering so independent saves get identical NORM indices
    final_sections: list[tuple[str | None, list[str]]] = []
    for hdr, body in rebuilt:
        if hdr is not None and _RES_HEADER_RE.match(hdr):
            hdr = _UID_STR_RE.sub(sub_str_uid, hdr)
        final_sections.append((hdr, body))
    return _format_resource_sections(final_sections)


def mask_terminal(text: str, work_dir: str = "", bin_path: str = "", home_dir: str = "") -> str:
    """Mask transient paths, executable path, object instance IDs, engine file:line lines, and movie-maker timings."""
    if bin_path:
        text = text.replace(bin_path, "godot")
    if work_dir:
        text = text.replace(work_dir, "/WORK")
    if home_dir:
        text = text.replace(home_dir, "/HOME")
    text = _USAGE_RE.sub(r"\1godot", text)
    text = _OBJ_ID_RE.sub(r"<\1#ID>", text)
    lines = []
    for line in text.splitlines():
        if _TIMING_LINE.match(line):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def _compare_unquoted_segment(g: str, s: str, *, rel_tol: float, abs_tol: float) -> bool:
    if g == s:
        return True
    if _NUM_RE.sub("<N>", g) != _NUM_RE.sub("<N>", s):
        return False
    graw = _NUM_RE.findall(g)
    sraw = _NUM_RE.findall(s)
    if len(graw) != len(sraw):
        return False
    for ga, sb in zip(graw, sraw):
        if _INT_TOK_RE.fullmatch(ga) and _INT_TOK_RE.fullmatch(sb):
            if int(ga) != int(sb):
                return False
            continue
        a, b = float(ga), float(sb)
        if math.isnan(a) or math.isnan(b):
            return False
        if not math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol):
            return False
    return True


def compare_text(gold: str, sub: str, *, rel_tol: float = 1e-5, abs_tol: float = 1e-9,
                 tscn: bool = False, exact: bool = False, strict_bytes: bool = False) -> bool:
    """Compare text line-by-line: quoted strings and integers match exactly; floats outside quotes use tolerance."""
    if tscn:
        gold = normalize_tscn(gold)
        sub = normalize_tscn(sub)
    if strict_bytes:
        return gold == sub
    if exact:
        return [line.rstrip() for line in gold.splitlines()] == [line.rstrip() for line in sub.splitlines()]
    if gold == sub:
        return True
    glines, slines = gold.splitlines(), sub.splitlines()
    if len(glines) != len(slines):
        return False
    for g, s in zip(glines, slines):
        if g == s:
            continue
        gparts = _QUOTED_SPLIT_RE.split(g)
        sparts = _QUOTED_SPLIT_RE.split(s)
        if len(gparts) != len(sparts):
            return False
        for idx, (gp, sp) in enumerate(zip(gparts, sparts)):
            if idx % 2 == 1:
                # Quoted string literal: exact match only (never apply float tolerance inside strings)
                if gp != sp:
                    return False
            elif not _compare_unquoted_segment(gp, sp, rel_tol=rel_tol, abs_tol=abs_tol):
                return False
    return True


def validate_wav(data: bytes) -> tuple[int, int, int, bytes] | None:
    """Strictly validate RIFF/WAVE PCM container headers, chunk bounds, and frame alignment."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    riff_size = struct.unpack_from("<I", data, 4)[0]
    if riff_size + 8 != len(data):
        return None
    off = 12
    fmt_info: tuple[int, int, int, int] | None = None
    pcm_data: bytes | None = None
    while off < len(data):
        if off + 8 > len(data):
            return None
        cid = data[off : off + 4]
        csize = struct.unpack_from("<I", data, off + 4)[0]
        off += 8
        if off + csize > len(data):
            return None
        payload = data[off : off + csize]
        off += csize
        if csize & 1:
            if off >= len(data):
                return None
            off += 1
        if cid == b"fmt ":
            if fmt_info is not None or csize < 16:
                return None
            audio_fmt, nch, sample_rate, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", payload, 0)
            if audio_fmt != 1 or nch < 1 or sample_rate < 1 or bits not in (8, 16, 32):
                return None
            expected_align = nch * (bits // 8)
            if block_align != expected_align or byte_rate != sample_rate * expected_align:
                return None
            fmt_info = (nch, bits // 8, sample_rate, block_align)
        elif cid == b"data":
            if fmt_info is None or pcm_data is not None:
                return None
            pcm_data = payload
    if fmt_info is None or pcm_data is None:
        return None
    nch, sw, sample_rate, block_align = fmt_info
    if len(pcm_data) % block_align != 0:
        return None
    return nch, sw, sample_rate, pcm_data


def compare_wav(gold_path: Path, sub_path: Path, *, max_rms_err: float = 0.015) -> bool:
    """Compare two uncompressed PCM WAV files after strict RIFF/fmt/data structure validation."""
    try:
        vg = validate_wav(gold_path.read_bytes())
        vs = validate_wav(sub_path.read_bytes())
    except OSError:
        return False
    if vg is None or vs is None:
        return False
    nch_g, sw_g, rate_g, bg = vg
    nch_s, sw_s, rate_s, bs = vs
    if (nch_g, sw_g, rate_g, len(bg)) != (nch_s, sw_s, rate_s, len(bs)):
        return False
    if bg == bs:
        return True
    if sw_g == 2:
        fmt = f"<{len(bg) // 2}h"
        scale = 32768.0
    elif sw_g == 1:
        fmt = f"<{len(bg)}B"
        scale = 128.0
    elif sw_g == 4:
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


def _validate_png_container(path: Path) -> bool:
    """Validate PNG signature and chunk framing, ensuring IHDR is first and IEND terminates the file."""
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return False
    off = 8
    first = True
    while off < len(raw):
        if off + 12 > len(raw):
            return False
        clen = struct.unpack_from(">I", raw, off)[0]
        ctype = raw[off + 4 : off + 8]
        off += 8
        if off + clen + 4 > len(raw):
            return False
        if first and ctype != b"IHDR":
            return False
        first = False
        off += clen + 4
        if ctype == b"IEND":
            return off == len(raw)
    return False


def compare_png(gold_path: Path, sub_path: Path, *, max_bad_frac: float = 0.002, fuzz_pct: int = 2) -> bool:
    """Compare two PNGs of identical size using ImageMagick as uid 10002 with clean env and netns isolation."""
    if not _validate_png_container(gold_path) or not _validate_png_container(sub_path):
        return False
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


def _canonical_project_binary_hash(payload: bytes) -> str | None:
    """Parse a Godot ECFG project.binary payload and return a key-order-independent SHA-256 hash."""
    if len(payload) < 8 or payload[:4] != b"ECFG":
        return None
    count = struct.unpack_from("<I", payload, 4)[0]
    off = 8
    records: list[tuple[bytes, bytes]] = []
    seen_keys: set[bytes] = set()
    for _ in range(count):
        if off + 4 > len(payload):
            return None
        klen = struct.unpack_from("<I", payload, off)[0]
        off += 4
        if klen > 65536 or off + klen + 4 > len(payload):
            return None
        key_b = payload[off : off + klen]
        off += klen
        vlen = struct.unpack_from("<I", payload, off)[0]
        off += 4
        if off + vlen > len(payload):
            return None
        val_b = payload[off : off + vlen]
        off += vlen
        if key_b in seen_keys:
            return None
        seen_keys.add(key_b)
        records.append((key_b, val_b))
    if off != len(payload):
        return None
    records.sort(key=lambda kv: kv[0])
    h = hashlib.sha256()
    h.update(b"ECFG_CANON\x00")
    for kb, vb in records:
        h.update(struct.pack("<II", len(kb), len(vb)))
        h.update(kb)
        h.update(vb)
    return h.hexdigest()


def _parse_pck_bytes(b: bytes) -> tuple[int, dict[str, tuple[int, int, str]]] | None:
    """Parse and MD5-verify a single Godot GDPC (.pck v2/v3/v4) archive with no equality shortcut."""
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
    max_member_end = file_base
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
        max_member_end = max(max_member_end, end)
        payload = b[start:end]
        if hashlib.md5(payload).digest() != md5_stored:
            return None
        norm_name = name.removeprefix("res://")
        if norm_name == "project.binary":
            canon_h = _canonical_project_binary_hash(payload)
            if canon_h is None:
                return None
            entries[name] = (fsize, eflags, f"ecfg:{canon_h}")
        else:
            entries[name] = (fsize, eflags, hashlib.sha256(payload).hexdigest())
    # Single-archive check: allow at most 64 bytes of zero alignment padding after directory/members
    archive_end = max(off, max_member_end)
    trailing = b[archive_end:]
    if len(trailing) > 64 or any(trailing):
        return None
    return pack_flags & 0x5, entries


def validate_pck_file(path: Path) -> bool:
    """Validate a single Godot .pck archive's header, bounds, non-empty directory, and per-member MD5."""
    try:
        parsed = _parse_pck_bytes(path.read_bytes())
    except OSError:
        return False
    return parsed is not None and len(parsed[1]) > 0


def compare_pck(gold_path: Path, sub_path: Path) -> bool:
    """Compare two Godot GDPC (.pck v2/v3/v4) archives by header/flags, bounds, MD5 integrity, and member contents."""
    try:
        bg, bs = gold_path.read_bytes(), sub_path.read_bytes()
    except OSError:
        return False
    eg, es = _parse_pck_bytes(bg), _parse_pck_bytes(bs)
    if eg is None or es is None:
        return False
    return eg == es


def _parse_zip64_extra(extra: bytes, need_usize: bool, need_csize: bool) -> tuple[int | None, int | None]:
    """Parse ZIP64 extended information extra field (0x0001) for 64-bit uncompressed/compressed sizes."""
    off = 0
    while off + 4 <= len(extra):
        eid, esize = struct.unpack_from("<HH", extra, off)
        off += 4
        if off + esize > len(extra):
            return None, None
        if eid == 0x0001:
            eoff = 0
            u64: int | None = None
            c64: int | None = None
            if need_usize:
                if eoff + 8 > esize:
                    return None, None
                u64 = struct.unpack_from("<Q", extra, off + eoff)[0]
                eoff += 8
            if need_csize:
                if eoff + 8 > esize:
                    return None, None
                c64 = struct.unpack_from("<Q", extra, off + eoff)[0]
                eoff += 8
            return u64, c64
        off += esize
    return None, None


def _validate_zip_local_headers(path: Path, zf: zipfile.ZipFile) -> bool:
    """Cross-check ZIP EOCD entry counts and every local file header (including ZIP64) against central dir."""
    try:
        infolist = zf.infolist()
        fsize = path.stat().st_size
        with path.open("rb") as f:
            # Verify EOCD (and ZIP64 EOCD if 0xFFFF) entry counts match central directory count
            tail_len = min(fsize, 22 + 65535)
            f.seek(fsize - tail_len)
            tail = f.read(tail_len)
            eocd_pos = -1
            search_end = len(tail)
            while True:
                idx = tail.rfind(b"PK\x05\x06", 0, search_end)
                if idx == -1:
                    break
                if idx + 22 <= len(tail):
                    clen = struct.unpack_from("<H", tail, idx + 20)[0]
                    if idx + 22 + clen == len(tail):
                        eocd_pos = idx
                        break
                search_end = idx
            if eocd_pos == -1:
                return False
            disk_no, cd_disk, disk_cnt, total_cnt, _cd_sz, _cd_off = struct.unpack_from("<HHHHII", tail, eocd_pos + 4)
            if disk_no != 0 or cd_disk != 0:
                return False
            if disk_cnt == 0xFFFF or total_cnt == 0xFFFF:
                eocd_abs = (fsize - tail_len) + eocd_pos
                if eocd_abs < 20:
                    return False
                f.seek(eocd_abs - 20)
                loc = f.read(20)
                if len(loc) != 20 or loc[:4] != b"PK\x06\x07":
                    return False
                z64_off = struct.unpack_from("<Q", loc, 8)[0]
                if z64_off + 56 > fsize:
                    return False
                f.seek(z64_off)
                z64 = f.read(56)
                if len(z64) != 56 or z64[:4] != b"PK\x06\x06":
                    return False
                z64_disk_cnt, z64_total_cnt = struct.unpack_from("<QQ", z64, 24)
                if z64_disk_cnt != len(infolist) or z64_total_cnt != len(infolist):
                    return False
            elif disk_cnt != len(infolist) or total_cnt != len(infolist):
                return False

            for info in infolist:
                f.seek(info.header_offset)
                hdr = f.read(30)
                if len(hdr) != 30:
                    return False
                (
                    sig,
                    _ver,
                    l_flag,
                    l_compress,
                    _l_time,
                    _l_date,
                    l_crc,
                    l_csize,
                    l_usize,
                    l_fname_len,
                    l_extra_len,
                ) = struct.unpack("<4sHHHHHIIIHH", hdr)
                if sig != b"PK\x03\x04":
                    return False
                if l_compress != info.compress_type:
                    return False
                if (l_flag & 0x0008) != (info.flag_bits & 0x0008):
                    return False
                fname_bytes = f.read(l_fname_len)
                if len(fname_bytes) != l_fname_len:
                    return False
                dec_name = fname_bytes.decode("utf-8" if (l_flag & 0x0800) else "cp437", errors="replace")
                if dec_name != info.filename:
                    return False
                extra_bytes = f.read(l_extra_len)
                if len(extra_bytes) != l_extra_len:
                    return False
                need_u64 = l_usize == 0xFFFFFFFF
                need_c64 = l_csize == 0xFFFFFFFF
                is_zip64 = need_u64 or need_c64
                if not (l_flag & 0x0008):
                    eff_usize = l_usize
                    eff_csize = l_csize
                    if is_zip64:
                        u64, c64 = _parse_zip64_extra(extra_bytes, need_u64, need_c64)
                        if need_u64:
                            if u64 is None:
                                return False
                            eff_usize = u64
                        if need_c64:
                            if c64 is None:
                                return False
                            eff_csize = c64
                    if l_crc != info.CRC or eff_csize != info.compress_size or eff_usize != info.file_size:
                        return False
                else:
                    if (l_crc, l_csize, l_usize) not in (
                        (0, 0, 0),
                        (0, 0xFFFFFFFF, 0xFFFFFFFF),
                        (info.CRC, info.compress_size, info.file_size),
                        (info.CRC, 0xFFFFFFFF, 0xFFFFFFFF),
                    ):
                        return False
                    dd_off = info.header_offset + 30 + l_fname_len + l_extra_len + info.compress_size
                    f.seek(dd_off)
                    dd = f.read(24)
                    if len(dd) < 12:
                        return False
                    has_sig = dd[:4] == b"PK\x07\x08"
                    base = 4 if has_sig else 0
                    matched_dd = False
                    # 32-bit data descriptor
                    if len(dd) >= base + 12:
                        d_crc, d_csize, d_usize = struct.unpack_from("<III", dd, base)
                        if d_crc == info.CRC and d_csize == info.compress_size and d_usize == info.file_size:
                            matched_dd = True
                    # 64-bit ZIP64 data descriptor
                    if not matched_dd and len(dd) >= base + 20:
                        d_crc, d_csize, d_usize = struct.unpack_from("<IQQ", dd, base)
                        if d_crc == info.CRC and d_csize == info.compress_size and d_usize == info.file_size:
                            matched_dd = True
                    if not matched_dd:
                        return False
        return True
    except (OSError, struct.error, ValueError):
        return False


def compare_zip(gold_path: Path, sub_path: Path) -> bool:
    """Compare two ZIP archives with strict local-header validation and member-by-member payload checks."""
    try:
        with zipfile.ZipFile(gold_path, "r") as zg, zipfile.ZipFile(sub_path, "r") as zs:
            if not _validate_zip_local_headers(gold_path, zg) or not _validate_zip_local_headers(sub_path, zs):
                return False
            names_g = sorted(zg.namelist())
            names_s = sorted(zs.namelist())
            if names_g != names_s:
                return False
            for n in names_g:
                ig, is_ = zg.getinfo(n), zs.getinfo(n)
                # Stock Godot ZIPReader only supports STORED (0) and DEFLATED (8) unencrypted entries.
                if is_.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or (is_.flag_bits & 0x1):
                    return False
                if ig.file_size != is_.file_size or is_.file_size > MAX_ZIP_MEMBER_BYTES:
                    return False
                if zg.read(n) != zs.read(n):
                    return False
            return True
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, ValueError):
        return False


def compare_xml(gold_path: Path, sub_path: Path) -> bool:
    """Compare two XML documents structurally (order-independent attributes, normalized whitespace)."""
    def _canon(elem: ET.Element) -> tuple[object, ...]:
        attrs = tuple(sorted((str(k), str(v)) for k, v in elem.attrib.items()))
        text = (elem.text or "").strip()
        tail = (elem.tail or "").strip()
        children = tuple(_canon(c) for c in elem)
        return (elem.tag, attrs, text, tail, children)

    try:
        eg = ET.fromstring(gold_path.read_bytes())
        es = ET.fromstring(sub_path.read_bytes())
    except (OSError, UnicodeDecodeError, LookupError, ValueError, ET.ParseError):
        return False
    return _canon(eg) == _canon(es)


def compare_file(
    gold_path: Path,
    sub_path: Path,
    work_gold: str = "",
    work_sub: str = "",
    *,
    rel_tol: float = 1e-5,
    abs_tol: float = 1e-9,
    fmt: str | None = None,
) -> bool:
    """Dispatch comparison by explicit format, file suffix, or container magic."""
    if not gold_path.is_file() or not sub_path.is_file():
        return False
    suf = (f".{fmt.lstrip('.').lower()}" if fmt else gold_path.suffix.lower())
    if not suf:
        try:
            head = gold_path.read_bytes()[:12]
        except OSError:
            return False
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            suf = ".png"
        elif len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            suf = ".wav"
        elif head.startswith(b"GDPC"):
            suf = ".pck"
        elif head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            suf = ".zip"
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
    if suf == ".gd":
        return compare_text(
            mask_terminal(gold_path.read_text(errors="replace"), work_gold),
            mask_terminal(sub_path.read_text(errors="replace"), work_sub),
            exact=True,
        )
    if suf == ".xml":
        return compare_xml(gold_path, sub_path)
    if suf in (".txt", ".json", ".cfg", ".csv", ".h"):
        return compare_text(
            mask_terminal(gold_path.read_text(errors="replace"), work_gold),
            mask_terminal(sub_path.read_text(errors="replace"), work_sub),
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
    return gold_path.read_bytes() == sub_path.read_bytes()
