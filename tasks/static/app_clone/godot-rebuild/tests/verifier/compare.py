"""Output masking, normalization, and comparison rules for Godot 4.8-stable grading."""
from __future__ import annotations

import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import zlib
from decimal import Decimal, InvalidOperation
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
_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?(?![A-Za-z_]|\.[A-Za-z0-9_])")
_INT_TOK_RE = re.compile(r"^[+-]?\d+$")
_ZERO_PAD_INT_RE = re.compile(r"^[+-]?0\d+$")
_QUOTED_SPLIT_RE = re.compile(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')')
_PROP_START_RE = re.compile(r"^\s*([A-Za-z0-9_./:-]+)\s*=\s*(.*)$")
_EXT_DECL_RE = re.compile(r'(?m)^(\[ext_resource\b[^\n]*?\bid=")([^"]+)"')
_SUB_DECL_RE = re.compile(r'(?m)^(\[sub_resource\b[^\n]*?\bid=")([^"]+)"')
_EXT_REF_RE = re.compile(r'(\bExtResource\(")([^"]+)"')
_SUB_REF_RE = re.compile(r'(\bSubResource\(")([^"]+)"')
_NODE_HEADER_RE = re.compile(r"(?m)^\[node\b[^\n]*\]$")
_RES_HEADER_RE = re.compile(r"(?m)^\[(?:gd_scene|gd_resource|ext_resource|sub_resource)\b[^\n]*\]$")
_REMAP_UID_RE = re.compile(r'(?m)^(uid\s*=\s*")uid://[a-z0-9]+(")$')
_QUOTED_RES_URI_RE = re.compile(r'"(res://[^"]+)"')
_REMAP_PATH_KEY_RE = re.compile(r"^path(?:\.[A-Za-z0-9_.-]+)?\s*=")
_DEPS_LIST_KEY_RE = re.compile(r"^(?:dest_files|files)\s*=")
_UNIQUE_ID_RE = re.compile(r"\bunique_id=(\d+)\b")


def norm_import_res_uri(res_uri: str) -> str | None:
    """Normalize a res:// import destination URI to a safe project-relative path (rejecting NUL, absolute, or '..')."""
    if "\x00" in res_uri or not res_uri.startswith("res://"):
        return None
    raw_rel = res_uri.removeprefix("res://")
    if not raw_rel or raw_rel.startswith("/") or ".." in raw_rel.split("/"):
        return None
    norm_rel = posixpath.normpath(raw_rel)
    if norm_rel.startswith(("..", "/")) or norm_rel in ("", "."):
        return None
    parts = norm_rel.split("/")
    if not parts[-1] or parts[-1] in (".", ".."):
        return None
    return norm_rel


def extract_import_dests(imp_txt: str) -> tuple[list[tuple[str, str | None, bool]], set[str]]:
    """Extract ordered destination URIs from .import [remap] path/path.* and [deps] dest_files/files.

    Returns (entries, remap_cache_norms) where each entry is (raw_uri, norm_rel, is_cache_product).
    A destination is treated as an internal cache product if its normalized path is under .godot/
    or is referenced by [remap] path/path.*.
    """
    remap_uris: list[str] = []
    deps_uris: list[str] = []
    section = ""
    in_deps_list = False
    for raw_ln in imp_txt.splitlines():
        s = raw_ln.strip()
        if not s or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s
            in_deps_list = False
            continue
        if section in ("", "[remap]") and _REMAP_PATH_KEY_RE.match(s):
            remap_uris.extend(_QUOTED_RES_URI_RE.findall(s))
        if section in ("", "[deps]"):
            if _DEPS_LIST_KEY_RE.match(s):
                in_deps_list = True
            if in_deps_list:
                deps_uris.extend(_QUOTED_RES_URI_RE.findall(s))
                if "]" in s:
                    in_deps_list = False
    remap_cache_norms: set[str] = set()
    for u in remap_uris:
        nr = norm_import_res_uri(u)
        if nr is not None:
            remap_cache_norms.add(nr)
    entries: list[tuple[str, str | None, bool]] = []
    seen_norms: set[str] = set()
    for u in (*remap_uris, *deps_uris):
        nr = norm_import_res_uri(u)
        if nr is None:
            entries.append((u, None, True))
        elif nr not in seen_norms:
            seen_norms.add(nr)
            is_cache = nr.startswith(".godot/") or nr in remap_cache_norms
            entries.append((u, nr, is_cache))
    return entries, remap_cache_norms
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
    remap_cache_norms: set[str] = set()
    for raw_hdr, body in sections:
        if raw_hdr == "[remap]":
            for bln in body:
                if _REMAP_PATH_KEY_RE.match(bln.strip()):
                    for u in _QUOTED_RES_URI_RE.findall(bln):
                        nr = norm_import_res_uri(u)
                        if nr is not None:
                            remap_cache_norms.add(nr)

    def _norm_import_line_uris(hdr: str | None, ln: str) -> str:
        s = ln.strip()
        if hdr == "[remap]" and not _REMAP_PATH_KEY_RE.match(s):
            return ln
        if hdr == "[deps]" and s.startswith("source_file"):
            return ln

        def _sub_quoted(m: re.Match[str]) -> str:
            raw_u = m.group(1)
            nr = norm_import_res_uri(raw_u)
            if nr is None or not (nr.startswith(".godot/") or nr in remap_cache_norms):
                return m.group(0)
            ext = Path(nr).suffix.lower()
            if not ext:
                return m.group(0)
            if nr not in imp_uri_map:
                imp_uri_map[nr] = f"res://.godot/imported/IMPORTED_{len(imp_uri_map)}{ext}"
            return f'"{imp_uri_map[nr]}"'

        return _QUOTED_RES_URI_RE.sub(_sub_quoted, ln)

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
            norm_body = [_norm_import_line_uris(hdr, ln) for ln in norm_body]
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

    def _visit_text(root_blob: str) -> None:
        def _scan(blob: str) -> list[str]:
            for em in _EXT_REF_RE.finditer(blob):
                eid = em.group(2)
                if eid in ext_by_id and eid not in ext_seen:
                    ext_seen.add(eid)
                    ext_order.append(eid)
            return [sm.group(2) for sm in _SUB_REF_RE.finditer(blob)]

        frames: list[tuple[str | None, list[str], int]] = [(None, _scan(root_blob), 0)]
        while frames:
            cur_sid, refs, pos = frames[-1]
            if pos < len(refs):
                frames[-1] = (cur_sid, refs, pos + 1)
                csid = refs[pos]
                if csid in sub_by_id and csid not in sub_seen:
                    sub_seen.add(csid)
                    shdr, sbody = sub_by_id[csid]
                    frames.append((csid, _scan(shdr + "\n" + "\n".join(sbody)), 0))
            else:
                frames.pop()
                if cur_sid is not None:
                    # Post-order: emit dependencies before dependents (matching valid Godot topological order)
                    sub_order.append(cur_sid)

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


_DIAG_LINE_RE = re.compile(r"^\s*(?:SCRIPT ERROR:|ERROR:|WARNING:|Parse Error:|at:\s+|[\(\[]\d+[\)\]]\s+)")
_CLI_REL_DIAG_RE = re.compile(
    r"(?:Can't load script:|Couldn't load project data at path|Invalid project path specified:)\s*",
    re.IGNORECASE,
)
_CLI_PROJ_DIR_DIAG_RE = re.compile(
    r'((?:Couldn\'t load project data at path|Invalid project path specified:)\s*")([^"]+)(")',
    re.IGNORECASE,
)
_PROJ_FRAME_REL_RE = re.compile(
    r"\((?!res://|user://|/)((?:\./)*[^():\s]+\.(?:gd|tscn|tres|gdshader|scn|res|cfg|godot|json|xml|pck|zip|txt|wav|png|glb|gltf|import|uid):\d+)\)"
)
_NATIVE_AT_FRAME_RE = re.compile(
    r"^\s+at:\s+.*\((?!res://|user://)[^():]+:\d+\)\s*$"
)
_PROJ_DIAG_REL_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])((?:\./)*[A-Za-z0-9_][A-Za-z0-9_./-]*\.(?:gd|tscn|tres|gdshader|scn|res|cfg|godot|json|xml|pck|zip|h|txt|wav|png|glb|gltf|import|uid))(?=$|[\s:'\",)\]]|\.(?:$|\s))"
)
_JOLT_JOB_WARN_RE = re.compile(
    r"^\s*WARNING:\s+Jolt Physics job system exceeded the maximum number of jobs\."
)
_JOLT_JOB_AT_RE = re.compile(r"^\s*at:\s+QueueJob\s+\(.*jolt_job_system")


def _norm_diag_rel(p: str) -> str:
    """Strip leading ./ and collapse redundant // and /./ segments inside a recognized diagnostic relative path."""
    while p.startswith("/"):
        p = p[1:]
    while p.startswith("./"):
        p = p[2:]
    while "//" in p:
        p = p.replace("//", "/")
    while "/./" in p:
        p = p.replace("/./", "/")
    return p


def _local_file_uri_variants(path_str: str) -> tuple[list[str], list[str]]:
    """Return (with_trailing_slash, exact) local file:// and file:/ URI prefixes for a directory path."""
    norm = path_str.rstrip("/")
    if not norm:
        return [], []
    exact_uris: list[str] = []
    candidates = [norm]
    try:
        resolved = str(Path(norm).resolve()).rstrip("/")
        if resolved and resolved not in candidates:
            candidates.append(resolved)
    except OSError:
        pass
    for cand in candidates:
        for raw in (f"file://{cand}", f"file:{cand}"):
            if raw not in exact_uris:
                exact_uris.append(raw)
        try:
            uri = Path(cand).as_uri().rstrip("/")
            if uri not in exact_uris:
                exact_uris.append(uri)
            if uri.startswith("file:///"):
                lh = "file://localhost/" + uri[len("file:///") :]
                if lh not in exact_uris:
                    exact_uris.append(lh)
                s1 = "file:/" + uri[len("file:///") :]
                if s1 not in exact_uris:
                    exact_uris.append(s1)
        except ValueError:
            pass
    # Longest prefixes first so file://localhost/... and file:///... match before file:/...
    exact_uris.sort(key=len, reverse=True)
    return [u + "/" for u in exact_uris], exact_uris


def mask_terminal(text: str, work_dir: str = "", bin_path: str = "", home_dir: str = "") -> str:
    """Mask transient paths, executable path, object instance IDs, engine file:line lines, and movie-maker timings."""
    if bin_path:
        text = text.replace(bin_path, "godot")
    work_norm = work_dir.rstrip("/") if work_dir else ""
    _, work_uri_exacts = _local_file_uri_variants(work_dir)
    _, home_uri_exacts = _local_file_uri_variants(home_dir)
    norm_lines: list[str] = []
    for ln in text.splitlines():
        if _CLI_REL_DIAG_RE.search(ln):
            for wu in work_uri_exacts:
                ln = re.sub(re.escape(wu) + r"/+", "", ln)
            if work_norm:
                ln = re.sub(re.escape(work_norm) + r"/+", "", ln)
            ln = re.sub(r"(script:\s*)(?:res://)?(?:\./)+", r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r"(script:\s*)res://", r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r'(path\s+")(?:res://)?(?:\./)+', r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r'(path\s+")res://', r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r'(specified:\s*")(?:res://)?(?:\./)+', r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r'(specified:\s*")res://', r"\1", ln, flags=re.IGNORECASE)
            ln = re.sub(r"(?<!:)/{2,}", "/", ln)
            ln = ln.replace("/./", "/")

            def _norm_proj_dir_match(m: re.Match[str]) -> str:
                tok = m.group(2)
                tok = re.sub(r"/{2,}", "/", tok)
                if len(tok) > 1:
                    tok = tok.rstrip("/")
                if not tok.startswith("/"):
                    norm = posixpath.normpath(tok)
                    if norm != ".." and not norm.startswith("../"):
                        tok = norm
                return f"{m.group(1)}{tok}{m.group(3)}"

            ln = _CLI_PROJ_DIR_DIAG_RE.sub(_norm_proj_dir_match, ln)
        elif _DIAG_LINE_RE.match(ln):
            is_at_line = bool(re.match(r"^\s*at:\s+", ln))
            if is_at_line and _NATIVE_AT_FRAME_RE.match(ln) and not _PROJ_FRAME_REL_RE.search(ln):
                # Preserve native engine `at:` frames (.h/.hpp/.c/.cpp/.rs) so _TIMING_LINE strips them consistently,
                # while still rewriting script/project frames (.gd/.tscn/...) and paths under work_dir to res://.
                in_work = (work_norm and work_norm in ln) or any(wu in ln for wu in work_uri_exacts)
                if not in_work:
                    norm_lines.append(ln)
                    continue
            for wu in work_uri_exacts:
                ln = re.sub(re.escape(wu) + r"/+", "res://", ln)
            if work_norm:
                ln = re.sub(re.escape(work_norm) + r"/+", "res://", ln)
            ln = re.sub(r"res:///+", "res://", ln)
            ln = re.sub(r"res://(?:\./)+", "res://", ln)
            ln = _PROJ_FRAME_REL_RE.sub(lambda m: f"(res://{_norm_diag_rel(m.group(1))})", ln)
            if not is_at_line:
                ln = _PROJ_DIAG_REL_RE.sub(lambda m: f"res://{_norm_diag_rel(m.group(1))}", ln)
            ln = re.sub(r"(res://[^\s:'\",)\]]+)", lambda m: "res://" + _norm_diag_rel(m.group(1)[6:]), ln)
        norm_lines.append(ln)
    text = "\n".join(norm_lines)
    if work_dir:
        for wu in work_uri_exacts:
            text = text.replace(wu, "/WORK")
        text = text.replace(work_dir, "/WORK")
    if home_dir:
        for hu in home_uri_exacts:
            text = text.replace(hu, "/HOME")
        text = text.replace(home_dir, "/HOME")
    text = _USAGE_RE.sub(r"\1godot", text)
    text = _OBJ_ID_RE.sub(r"<\1#ID>", text)
    lines = []
    skip_jolt_at = False
    for line in text.splitlines():
        if _JOLT_JOB_WARN_RE.match(line):
            skip_jolt_at = True
            continue
        if skip_jolt_at:
            skip_jolt_at = False
            if _JOLT_JOB_AT_RE.match(line):
                continue
        if _TIMING_LINE.match(line):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


_VISUAL_STDOUT_TRANSIENT_RE = re.compile(
    r"^(?:"
    r"Godot Engine v\S+|"
    r"OpenGL API |Vulkan |Metal |Direct3D |Using Device:|"
    r"MovieWriter |Movie Maker mode enabled,|Done recording movie at path:|Encoding time:|Wrote \d+ frames|"
    r"-{20,}$|"
    r"Running in headless|Switching to |"
    r"EditorSettings:|Regenerating editor|Editing project:|Checking for |"
    r"Scanning |Reimporting |"
    r"WARNING:\s+(?:Could not set V-Sync|Keeping screen on|X11|Vulkan|OpenGL|Shader cache|Audio|ALSA|PulseAudio|DBus|Font|DisplayServer|XR|Input|Joypad)"
    r")"
)
_VISUAL_STDERR_FATAL_RE = re.compile(
    r"^\s*(?:ERROR:|SCRIPT ERROR:|USER ERROR:|Parse Error:|SHADER ERROR:|FATAL:)"
)


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_IMPORT_STDOUT_TRANSIENT_RE = re.compile(
    r"^(?:"
    r"\[\s*(?:\d+%|DONE)\s*\]|"
    r"Importing\b|Reimporting\b|Scanning\b|Updating\b|Saving\b"
    r")"
)
_IMPORT_STDERR_TRANSIENT_RE = re.compile(
    r"^\s*WARNING:\s+(?:Could not set V-Sync|Keeping screen on|X11|Vulkan|OpenGL|Shader cache|Audio|ALSA|PulseAudio|DBus|Font|DisplayServer|XR|Input|Joypad|Running as root)"
)


_VISUAL_STDERR_TRANSIENT_RE = re.compile(
    r"^(?:"
    r"\s*WARNING:\s+(?:Could not set V-Sync|Keeping screen on|X11|Vulkan|OpenGL|Shader cache|Audio|ALSA|PulseAudio|DBus|Font|DisplayServer|XR|Input|Joypad|Running as root|lavapipe|Mesa|Your video card|Blend file import|No editor)|"
    r"\s*(?:MESA|libGL|glx|ALSA lib|dbus\[|vkCreate|llvmpipe):"
    r")"
)
_VISUAL_STDERR_AT_RE = re.compile(r"^\s+at:\s+")


def mask_visual_terminal(
    stdout: str, stderr: str, work_dir: str = "", bin_path: str = "", home_dir: str = ""
) -> tuple[str, str]:
    """Extract deterministic script stdout lines and unexpected error diagnostics from both streams for movie_* and editor_gui modes."""
    out_clean = _ANSI_ESCAPE_RE.sub("", stdout)
    err_clean = _ANSI_ESCAPE_RE.sub("", stderr)
    out_m = mask_terminal(out_clean, work_dir, bin_path, home_dir)
    out_lines = [
        ln
        for ln in out_m.splitlines()
        if ln.strip() and (_VISUAL_STDERR_FATAL_RE.match(ln) or not _VISUAL_STDOUT_TRANSIENT_RE.match(ln))
    ]
    err_m = mask_terminal(err_clean, work_dir, bin_path, home_dir)
    err_lines: list[str] = []
    skip_transient_at = False
    for ln in err_m.splitlines():
        if not ln.strip():
            skip_transient_at = False
            continue
        if _VISUAL_STDERR_FATAL_RE.match(ln):
            skip_transient_at = False
            err_lines.append(ln)
            continue
        if _VISUAL_STDERR_TRANSIENT_RE.match(ln):
            skip_transient_at = True
            continue
        if skip_transient_at and _VISUAL_STDERR_AT_RE.match(ln):
            continue
        skip_transient_at = False
        err_lines.append(ln)
    return "\n".join(out_lines), "\n".join(err_lines)


def mask_import_terminal(
    stdout: str, stderr: str, work_dir: str = "", bin_path: str = "", home_dir: str = ""
) -> tuple[str, str]:
    """Normalize --import stdout/stderr: strip ANSI escapes and transient progress/banners while keeping stable output and all error diagnostics."""
    out_clean = _ANSI_ESCAPE_RE.sub("", stdout)
    err_clean = _ANSI_ESCAPE_RE.sub("", stderr)
    out_m = mask_terminal(out_clean, work_dir, bin_path, home_dir)
    out_lines = [
        ln
        for ln in out_m.splitlines()
        if ln.strip()
        and (
            _VISUAL_STDERR_FATAL_RE.match(ln)
            or (not _VISUAL_STDOUT_TRANSIENT_RE.match(ln) and not _IMPORT_STDOUT_TRANSIENT_RE.match(ln))
        )
    ]
    err_m = mask_terminal(err_clean, work_dir, bin_path, home_dir)
    err_lines = [
        ln
        for ln in err_m.splitlines()
        if ln.strip() and (_VISUAL_STDERR_FATAL_RE.match(ln) or not _IMPORT_STDERR_TRANSIENT_RE.match(ln))
    ]
    return "\n".join(out_lines), "\n".join(err_lines)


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
        if _ZERO_PAD_INT_RE.fullmatch(ga) or _ZERO_PAD_INT_RE.fullmatch(sb):
            # Leading-zero padded formatting (e.g. %05d -> 00042, 01) must match literally
            if ga != sb:
                return False
            continue
        if _INT_TOK_RE.fullmatch(ga):
            if _INT_TOK_RE.fullmatch(sb):
                try:
                    if int(ga) != int(sb):
                        return False
                except ValueError:
                    return ga == sb
                continue
            try:
                da, db = Decimal(ga), Decimal(sb)
            except (InvalidOperation, ValueError):
                return False
            if not db.is_finite() or da != db:
                return False
            continue
        try:
            a, b = float(ga), float(sb)
        except ValueError:
            return False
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
        if g.startswith("fmt:") or s.startswith("fmt:"):
            return False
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


_KSDATAFORMAT_SUBTYPE_PCM = b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
_STANDARD_CHANNEL_MASKS = {
    1: {0, 0x4},
    2: {0, 0x3},
    4: {0, 0x33, 0x107},
    6: {0, 0x3F, 0x60F},
    8: {0, 0x63F},
}


def validate_wav(data: bytes) -> tuple[int, int, int, bytes] | None:
    """Strictly validate RIFF/WAVE integer PCM (format 1 or equivalent WAVE_FORMAT_EXTENSIBLE 0xFFFE) headers and bounds."""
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
            if nch < 1 or sample_rate < 1 or bits not in (8, 16, 32):
                return None
            if audio_fmt == 0xFFFE:
                if csize < 40:
                    return None
                cb_size, valid_bits, ch_mask = struct.unpack_from("<HHI", payload, 16)
                subfmt = payload[24:40]
                if cb_size < 22 or subfmt != _KSDATAFORMAT_SUBTYPE_PCM:
                    return None
                if valid_bits not in (0, bits):
                    return None
                allowed_masks = _STANDARD_CHANNEL_MASKS.get(nch)
                if allowed_masks is not None:
                    if ch_mask not in allowed_masks:
                        return None
                elif ch_mask != 0 and ch_mask.bit_count() != nch:
                    return None
            elif audio_fmt != 1:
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
        if name in entries:
            return None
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
                bg, bs = zg.read(n), zs.read(n)
                if n.removeprefix("res://") == "project.binary":
                    hg = _canonical_project_binary_hash(bg)
                    hs = _canonical_project_binary_hash(bs)
                    if hg is None or hs is None or hg != hs:
                        return False
                elif bg != bs:
                    return False
            return True
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, ValueError):
        return False


def compare_xml(gold_path: Path, sub_path: Path) -> bool:
    """Compare two XML documents structurally (iterative, depth-bounded, order-independent attributes)."""
    MAX_XML_DEPTH = 256

    def _canon_iter(root: ET.Element) -> list[tuple[object, ...]] | None:
        events: list[tuple[object, ...]] = []
        stack: list[tuple[ET.Element, int, bool]] = [(root, 0, False)]
        while stack:
            elem, depth, leaving = stack.pop()
            if leaving:
                events.append(("END", elem.tag))
                continue
            if depth > MAX_XML_DEPTH:
                return None
            attrs = tuple(sorted((str(k), str(v)) for k, v in elem.attrib.items()))
            text = (elem.text or "").strip()
            tail = (elem.tail or "").strip()
            events.append(("START", elem.tag, attrs, text, tail))
            stack.append((elem, depth, True))
            for child in reversed(list(elem)):
                stack.append((child, depth + 1, False))
        return events

    try:
        eg = ET.fromstring(gold_path.read_bytes())
        es = ET.fromstring(sub_path.read_bytes())
        cg = _canon_iter(eg)
        cs = _canon_iter(es)
    except (OSError, UnicodeDecodeError, LookupError, ValueError, ET.ParseError, RecursionError):
        return False
    return cg is not None and cs is not None and cg == cs


def _loads_json_strict(raw: bytes) -> object:
    """Parse strict UTF-8 JSON using exact int/Decimal numbers while rejecting duplicate object keys."""
    def _no_dup_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        out: dict[str, object] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"duplicate JSON object key: {k!r}")
            out[k] = v
        return out

    return json.loads(
        raw.decode("utf-8", errors="strict"),
        parse_float=Decimal,
        parse_int=int,
        object_pairs_hook=_no_dup_pairs,
    )


def compare_json(
    gold_path: Path,
    sub_path: Path,
    *,
    rel_tol: float = 1e-5,
    abs_tol: float = 1e-9,
) -> bool:
    """Compare two JSON files structurally: reject duplicate keys, compare gold integers exactly, floats within tolerance."""
    try:
        gb = gold_path.read_bytes()
        sb = sub_path.read_bytes()
    except OSError:
        return False
    if gb == sb:
        try:
            _loads_json_strict(gb)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError, InvalidOperation):
            return False
        return True
    try:
        ga = _loads_json_strict(gb)
        sa = _loads_json_strict(sb)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError, InvalidOperation):
        return False
    d_rel = Decimal(str(rel_tol))
    d_abs = Decimal(str(abs_tol))
    stack: list[tuple[object, object]] = [(ga, sa)]
    while stack:
        a, b = stack.pop()
        if type(a) is bool or type(b) is bool:
            if type(a) is not bool or type(b) is not bool or a != b:
                return False
        elif type(a) is int:
            if type(b) is int:
                if a != b:
                    return False
            elif isinstance(b, Decimal):
                if not b.is_finite() or Decimal(a) != b:
                    return False
            else:
                return False
        elif isinstance(a, Decimal):
            if type(b) is int:
                db = Decimal(b)
            elif isinstance(b, Decimal):
                db = b
            else:
                return False
            if not (a.is_finite() and db.is_finite()):
                return False
            tol = max(d_rel * max(abs(a), abs(db)), d_abs)
            if abs(a - db) > tol:
                return False
        elif type(a) is dict and type(b) is dict:
            if a.keys() != b.keys():
                return False
            for k in a:
                stack.append((a[k], b[k]))
        elif type(a) is list and type(b) is list:
            if len(a) != len(b):
                return False
            for i in range(len(a)):
                stack.append((a[i], b[i]))
        else:
            if type(a) is not type(b) or a != b:
                return False
    return True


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
    if suf == ".json":
        return compare_json(gold_path, sub_path, rel_tol=rel_tol, abs_tol=abs_tol)
    if suf in (".txt", ".h"):
        gt = gold_path.read_text(errors="replace")
        st = sub_path.read_text(errors="replace")
        if work_gold:
            gt = gt.replace(work_gold, "/WORK")
        if work_sub:
            st = st.replace(work_sub, "/WORK")
        return compare_text(gt, st, exact=True)
    if suf in (".cfg", ".csv"):
        gt = gold_path.read_text(errors="replace")
        st = sub_path.read_text(errors="replace")
        if work_gold:
            gt = gt.replace(work_gold, "/WORK")
        if work_sub:
            st = st.replace(work_sub, "/WORK")
        return compare_text(
            gt,
            st,
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
    return gold_path.read_bytes() == sub_path.read_bytes()
