#!/usr/bin/env python3
"""Safe text file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular strictly valid UTF-8 text file inside /cua/sub and /cua/ref without following
symlinks, parses Godot .tscn/.tres/project.godot/.gd/.gdshader syntax with quote-aware comment
handling and last-assignment-wins semantics, and emits compact structured verdicts before any
preview truncation.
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

_SCENE_UID_RE = re.compile(r'\[gd_scene\b[^\n]*\buid="(uid://[a-z0-9]+)"')
_SUB_HDR_RE = re.compile(r'^\[sub_resource\b[^\n]*\btype="([^"]+)"[^\n]*\bid="([^"]+)"')
_SUB_HDR_ALT_RE = re.compile(r'^\[sub_resource\b[^\n]*\bid="([^"]+)"[^\n]*\btype="([^"]+)"')
_EXT_HDR_RE = re.compile(r'^\[ext_resource\b[^\n]*\]$')
_NODE_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_SUB_REF_RE = re.compile(r'SubResource\(\s*"([^"]+)"\s*\)')
_EXT_REF_RE = re.compile(r'ExtResource\(\s*"([^"]+)"\s*\)')
_DICT_SUB_ENTRY_RE = re.compile(r'&?"([^"]*)"\s*:\s*SubResource\(\s*"([^"]+)"\s*\)')
_LIB_PROP_RE = re.compile(r'^libraries/(?:@"([^"]*)"|([A-Za-z0-9_.-]*))$')
_VEC2_RE = re.compile(
    r'^Vector2\(\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*,\s*'
    r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*\)$'
)
_BUS_NAME_KEY_RE = re.compile(r"^bus/(\d+)/name$")
_BUS_EFF_KEY_RE = re.compile(r"^bus/(\d+)/effect/(\d+)/effect$")
_BUS_EN_KEY_RE = re.compile(r"^bus/(\d+)/effect/(\d+)/enabled$")
_SHADER_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*")
_ALBEDO_RE = re.compile(r"\bALBEDO\s*=\s*([^;\n]+);")
_GD_CONST_RE = re.compile(r"(?m)^\s*const\s+([A-Za-z_]\w*)(?:\s*:\s*[^=]+)?\s*:?=\s*([^\n#]+)")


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
        try:
            return raw.decode("utf-8"), None
        except UnicodeDecodeError:
            return None, "non-UTF-8 binary file not supported by text inspector"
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


def _strip_godot_comment(line: str) -> str:
    """Strip an unquoted trailing ';' comment from a Godot text-resource or ConfigFile line."""
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if in_quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
        else:
            if ch == '"':
                in_quote = ch
            elif ch == ";":
                return line[:idx].rstrip()
    return line.rstrip()


def _parse_godot_string(val: str) -> str | None:
    """Parse a Godot String ("...") or StringName (&"...") literal, returning None for non-strings."""
    s = val.strip()
    if s.startswith('&"') and s.endswith('"') and len(s) >= 3:
        s = s[1:]
    if not (s.startswith('"') and s.endswith('"') and len(s) >= 2):
        return None
    inner = s[1:-1]
    # Reject unescaped inner double quotes (malformed trailing tokens)
    escaped = False
    for ch in inner:
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return None
    return inner


def _parse_godot_decimal(val: str) -> Decimal | None:
    try:
        d = Decimal(val.strip())
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _bracket_delta(line: str, state: list[object]) -> None:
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
            if ch == '"':
                in_quote = ch
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
    state[0] = depth
    state[1] = in_quote


def _parse_sections(text: str) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    hdr = ""
    body: list[str] = []
    for raw_line in text.splitlines():
        cleaned = _strip_godot_comment(raw_line)
        s = cleaned.strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]") and "=" not in s.split(" ", 1)[0]:
            if hdr or body:
                sections.append((hdr, body))
            hdr = s
            body = []
        else:
            body.append(cleaned)
    if hdr or body:
        sections.append((hdr, body))
    return sections


def _parse_section_props(body: list[str]) -> dict[str, str]:
    """Parse multiline key = value assignments in a section with last-assignment-wins semantics."""
    props: dict[str, str] = {}
    idx = 0
    while idx < len(body):
        st = body[idx].strip()
        if "=" not in st:
            idx += 1
            continue
        k, _, v0 = st.partition("=")
        key = k.strip()
        chunks = [v0.strip()]
        state: list[object] = [0, None]
        _bracket_delta(v0, state)
        idx += 1
        while idx < len(body) and (int(state[0]) > 0 or state[1] is not None):
            nxt = body[idx].strip()
            chunks.append(nxt)
            _bracket_delta(nxt, state)
            idx += 1
        props[key] = "\n".join(chunks).strip()
    return props


def _is_loadable_tscn(root: Path, rel: str) -> bool:
    txt, err = _read_safe(root, rel)
    if err is not None or not txt:
        return False
    for raw_line in txt.splitlines():
        s = _strip_godot_comment(raw_line).strip()
        if not s:
            continue
        return s.startswith("[gd_scene") and s.endswith("]")
    return False


def _parse_project_application(
    root: Path, rel: str, proj_txt: str
) -> tuple[str | None, str | None, bool, str]:
    """Parse effective [application] config/name & run/main_scene with Godot-compatible overrides and comments."""
    app_name: str | None = None
    main_raw: str | None = None
    main_invalid: str | None = None
    in_app = False
    clean_lines: list[str] = []
    for raw_line in proj_txt.splitlines():
        cleaned = _strip_godot_comment(raw_line)
        st = cleaned.strip()
        if not st:
            continue
        if st.startswith("[") and st.endswith("]") and "=" not in st.split(" ", 1)[0]:
            in_app = st == "[application]"
        elif in_app and "=" in st:
            k, _, v = st.partition("=")
            k = k.strip()
            v = v.strip()
            if k == "config/name":
                parsed = _parse_godot_string(v)
                app_name = parsed if parsed is not None else f"INVALID({v})"
            elif k == "run/main_scene":
                parsed = _parse_godot_string(v)
                if parsed is not None:
                    main_raw = parsed
                    main_invalid = None
                else:
                    main_raw = None
                    main_invalid = f"INVALID({v})"
        clean_lines.append(cleaned)

    resolved: str | None = None
    loadable = False
    proj_dir = Path(rel).parent
    if main_invalid is not None:
        resolved = main_invalid
    elif main_raw is not None:
        if main_raw.startswith("uid://"):
            try:
                base_dir = root / proj_dir
                for cand in sorted(base_dir.rglob("*.tscn")):
                    if cand.is_symlink() or not cand.is_file():
                        continue
                    rel_to_proj = cand.relative_to(base_dir).as_posix()
                    hdr_txt, err = _read_safe(root, str(proj_dir / rel_to_proj))
                    if err is None and hdr_txt:
                        um = _SCENE_UID_RE.search(hdr_txt)
                        if um and um.group(1) == main_raw:
                            resolved = f"res://{rel_to_proj}"
                            loadable = _is_loadable_tscn(root, str(proj_dir / rel_to_proj))
                            break
            except OSError:
                pass
            if resolved is None:
                resolved = f"UNRESOLVED({main_raw})"
        elif main_raw.startswith("res://"):
            target_rel = main_raw.removeprefix("res://")
            _, err = _read_safe(root, str(proj_dir / target_rel))
            if err is None:
                resolved = main_raw
                loadable = _is_loadable_tscn(root, str(proj_dir / target_rel))
            else:
                resolved = f"MISSING({main_raw})"
        else:
            resolved = main_raw

    norm_lines: list[str] = []
    in_app2 = False
    for line in clean_lines:
        st = line.strip()
        if st.startswith("[") and st.endswith("]") and "=" not in st.split(" ", 1)[0]:
            in_app2 = st == "[application]"
            norm_lines.append(st)
            continue
        if in_app2 and "=" in st:
            k, _, v = st.partition("=")
            k = k.strip()
            v = v.strip()
            if (
                k == "run/main_scene"
                and resolved is not None
                and not resolved.startswith(("UNRESOLVED(", "MISSING(", "INVALID("))
            ):
                norm_lines.append(f'run/main_scene="{resolved}"')
                continue
            norm_lines.append(f"{k}={v}")
            continue
        norm_lines.append(line.rstrip())
    return app_name, resolved, loadable, "\n".join(norm_lines)


def _fmt_dec(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return "0" if s == "-0" else s


def _summarize_nodes(tscn_txt: str) -> str:
    """Summarize [node ...] entries with serialized offsets, anchors, min_size, effective size, and instances/scripts."""
    ext_paths: dict[str, str] = {}
    sections = _parse_sections(tscn_txt)
    for hdr, _ in sections:
        if _EXT_HDR_RE.match(hdr):
            attrs = dict(_NODE_ATTR_RE.findall(hdr))
            if "id" in attrs and "path" in attrs:
                ext_paths[attrs["id"]] = attrs["path"]

    items: list[str] = []
    for hdr, body in sections:
        if not hdr.startswith("[node "):
            continue
        attrs = dict(_NODE_ATTR_RE.findall(hdr))
        name = attrs.get("name", "?")
        ntype = attrs.get("type", "Instance" if "instance=" in hdr else "?")
        parent = attrs.get("parent", "<root>")
        props = _parse_section_props(body)

        details: list[str] = [f"parent={parent}"]
        inst_m = _EXT_REF_RE.search(hdr)
        if "instance=" in hdr and inst_m:
            details.append(f"instance={ext_paths.get(inst_m.group(1), inst_m.group(1))}")
        if "script" in props:
            sm = _EXT_REF_RE.search(props["script"])
            if sm:
                details.append(f"script={ext_paths.get(sm.group(1), sm.group(1))}")

        off_keys = ("offset_left", "offset_top", "offset_right", "offset_bottom")
        anc_keys = ("anchor_left", "anchor_top", "anchor_right", "anchor_bottom")
        has_off = any(k in props for k in off_keys)
        has_anc = any(k in props for k in anc_keys)
        has_min = "custom_minimum_size" in props

        if has_off or has_anc or has_min:
            ol = _parse_godot_decimal(props.get("offset_left", "0"))
            ot = _parse_godot_decimal(props.get("offset_top", "0"))
            or_ = _parse_godot_decimal(props.get("offset_right", "0"))
            ob = _parse_godot_decimal(props.get("offset_bottom", "0"))
            if None in (ol, ot, or_, ob):
                details.append("off=INVALID")
            else:
                assert ol is not None and ot is not None and or_ is not None and ob is not None
                sw = or_ - ol
                sh = ob - ot
                details.append(f"off=({_fmt_dec(ol)},{_fmt_dec(ot)},{_fmt_dec(or_)},{_fmt_dec(ob)})")
                details.append(f"size=({_fmt_dec(sw)},{_fmt_dec(sh)})")
                if has_min:
                    mm = _VEC2_RE.match(props["custom_minimum_size"])
                    if mm:
                        mw = _parse_godot_decimal(mm.group(1))
                        mh = _parse_godot_decimal(mm.group(2))
                        if mw is not None and mh is not None:
                            ew, eh = max(sw, mw), max(sh, mh)
                            details.append(f"min=({_fmt_dec(mw)},{_fmt_dec(mh)})")
                            details.append(f"eff_size=({_fmt_dec(ew)},{_fmt_dec(eh)})")
                        else:
                            details.append("min=INVALID")
                    else:
                        details.append(f"min={props['custom_minimum_size']}")
                else:
                    details.append(f"eff_size=({_fmt_dec(sw)},{_fmt_dec(sh)})")
            if has_anc:
                al = _parse_godot_decimal(props.get("anchor_left", "0"))
                at = _parse_godot_decimal(props.get("anchor_top", "0"))
                ar = _parse_godot_decimal(props.get("anchor_right", "0"))
                ab = _parse_godot_decimal(props.get("anchor_bottom", "0"))
                if None in (al, at, ar, ab):
                    details.append("anchors=INVALID")
                else:
                    assert al is not None and at is not None and ar is not None and ab is not None
                    details.append(f"anchors=({_fmt_dec(al)},{_fmt_dec(at)},{_fmt_dec(ar)},{_fmt_dec(ab)})")
            else:
                details.append("anchors=(0,0,0,0)")
        for extra_k in ("scale", "rotation", "position"):
            if extra_k in props:
                details.append(f"{extra_k}={props[extra_k]}")
        items.append(f"{name}:{ntype}({','.join(details)})")
    return "; ".join(items)


def _extract_named_animations(tscn_txt: str) -> tuple[bool, dict[str, str]]:
    """Resolve ONLY AnimationPlayer-assigned libraries -> qualified animation names -> effective Decimal lengths."""
    sub_types: dict[str, str] = {}
    sub_props: dict[str, dict[str, str]] = {}
    has_anim_player = False
    # list of (library_prefix, library_subresource_id)
    assigned_libs: list[tuple[str, str]] = []

    for hdr, body in _parse_sections(tscn_txt):
        props = _parse_section_props(body)
        m = _SUB_HDR_RE.match(hdr)
        if m:
            sub_types[m.group(2)] = m.group(1)
            sub_props[m.group(2)] = props
            continue
        m2 = _SUB_HDR_ALT_RE.match(hdr)
        if m2:
            sub_types[m2.group(1)] = m2.group(2)
            sub_props[m2.group(1)] = props
            continue
        if hdr.startswith("[node ") and 'type="AnimationPlayer"' in hdr:
            has_anim_player = True
            lib_map: dict[str, str] = {}
            if "libraries" in props:
                for lib_name, sid in _DICT_SUB_ENTRY_RE.findall(props["libraries"]):
                    lib_map[lib_name] = sid
            for pk, pv in props.items():
                lm = _LIB_PROP_RE.match(pk)
                if lm:
                    lib_name = lm.group(1) if lm.group(1) is not None else (lm.group(2) or "")
                    sm = _SUB_REF_RE.search(pv)
                    if sm:
                        lib_map[lib_name] = sm.group(1)
            for lib_name, sid in sorted(lib_map.items()):
                assigned_libs.append((lib_name, sid))

    if not has_anim_player:
        return False, {}

    result: dict[str, str] = {}
    for lib_name, lid in assigned_libs:
        if sub_types.get(lid) != "AnimationLibrary":
            result[f"{lib_name}/<lib>" if lib_name else "<lib>"] = f"UNRESOLVED({lid})"
            continue
        lprops = sub_props.get(lid, {})
        data_blob = lprops.get("_data", "")
        for aname, asid in _DICT_SUB_ENTRY_RE.findall(data_blob):
            qname = f"{lib_name}/{aname}" if lib_name else aname
            if sub_types.get(asid) != "Animation":
                result[qname] = f"UNRESOLVED({asid})"
                continue
            aprops = sub_props.get(asid, {})
            if "length" in aprops:
                ld = _parse_godot_decimal(aprops["length"])
                result[qname] = _fmt_dec(ld) if ld is not None else f"INVALID({aprops['length']})"
            else:
                result[qname] = "1"
    return True, result


def _anim_maps_equal(a: dict[str, str], b: dict[str, str]) -> bool:
    if not a or set(a.keys()) != set(b.keys()):
        return False
    try:
        return all(Decimal(a[k]) == Decimal(b[k]) for k in a)
    except InvalidOperation:
        return False


def _summarize_bus_layout(tres_txt: str) -> str:
    """Resolve bus names and SubResource-linked AudioEffect types strictly from the [resource] section."""
    sub_types: dict[str, str] = {}
    res_props: dict[str, str] = {}
    for hdr, body in _parse_sections(tres_txt):
        m = _SUB_HDR_RE.match(hdr)
        if m:
            sub_types[m.group(2)] = m.group(1)
            continue
        m2 = _SUB_HDR_ALT_RE.match(hdr)
        if m2:
            sub_types[m2.group(1)] = m2.group(2)
            continue
        if hdr == "[resource]":
            res_props.update(_parse_section_props(body))

    buses: dict[str, str] = {}
    eff_refs: dict[tuple[str, str], str] = {}
    eff_ens: dict[tuple[str, str], str] = {}
    for k, v in res_props.items():
        mn = _BUS_NAME_KEY_RE.match(k)
        if mn:
            parsed = _parse_godot_string(v)
            buses[mn.group(1)] = parsed if parsed is not None else f"INVALID({v})"
            continue
        me = _BUS_EFF_KEY_RE.match(k)
        if me:
            sm = _SUB_REF_RE.search(v)
            eff_refs[(me.group(1), me.group(2))] = sm.group(1) if sm else f"INVALID({v})"
            continue
        men = _BUS_EN_KEY_RE.match(k)
        if men:
            eff_ens[(men.group(1), men.group(2))] = v.strip()

    parts: list[str] = []
    all_b = sorted(set(buses.keys()) | {b for b, _ in eff_refs} | {b for b, _ in eff_ens}, key=int)
    for b in all_b:
        bname = buses.get(b, "Master" if b == "0" else f"BUS_{b}")
        slots = sorted({e for bb, e in set(eff_refs) | set(eff_ens) if bb == b}, key=int)
        slist: list[str] = []
        for e in slots:
            sid = eff_refs.get((b, e))
            if sid is None:
                etype = "MISSING_EFFECT_REF"
            elif sid.startswith("INVALID("):
                etype = sid
            else:
                etype = sub_types.get(sid, f"UNRESOLVED({sid})")
            en = eff_ens.get((b, e), "missing")
            slist.append(f"eff{e}:{etype}(enabled={en})")
        parts.append(f"{b}:{bname}[{','.join(slist)}]")
    return "; ".join(parts)


def _extract_shader_albedos(shader_txt: str) -> list[str]:
    stripped = _SHADER_COMMENT_RE.sub("", shader_txt)
    return [m.group(1).strip() for m in _ALBEDO_RE.finditer(stripped)]


def _extract_gd_consts(gd_txt: str) -> list[str]:
    return [f"{m.group(1)}={m.group(2).strip()}" for m in _GD_CONST_RE.finditer(gd_txt)]


def _analyze_side(root: Path, rel: str, txt: str) -> dict[str, object]:
    info: dict[str, object] = {}
    is_tscn = rel.endswith(".tscn")
    is_proj = Path(rel).name == "project.godot"
    is_bus = rel.endswith("default_bus_layout.tres")
    is_shader = rel.endswith(".gdshader")
    is_gd = rel.endswith(".gd")
    if is_proj:
        app_name, ms, loadable, norm = _parse_project_application(root, rel, txt)
        info["project_name"] = app_name
        info["main_scene"] = ms
        info["main_scene_loadable"] = loadable
        info["proj_norm"] = norm
    if is_tscn:
        info["nodes"] = _summarize_nodes(txt)
        has_ap, amap = _extract_named_animations(txt)
        if has_ap:
            info["anim_map"] = amap
    if is_bus:
        info["bus_layout"] = _summarize_bus_layout(txt)
    if is_shader:
        info["shader_albedo"] = _extract_shader_albedos(txt)
    if is_gd:
        info["gd_consts"] = _extract_gd_consts(txt)
    return info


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

    ref_info = _analyze_side(REF_ROOT, rel, ref_txt) if ref_txt is not None else {}
    sub_info = _analyze_side(SUB_ROOT, rel, sub_txt) if sub_txt is not None else {}

    is_tscn = rel.endswith((".tscn", ".tres"))
    is_strict = rel.endswith((".gd", ".gdshader"))
    is_proj = Path(rel).name == "project.godot"

    # Emit compact verdicts FIRST so they never get clipped by downstream output caps
    if ref_err is not None or sub_err is not None:
        print("MATCH: MISSING_OR_UNREADABLE")
    elif sub_txt is not None and ref_txt is not None:
        ref_cmp = str(ref_info["proj_norm"]) if is_proj and "proj_norm" in ref_info else ref_txt
        sub_cmp = str(sub_info["proj_norm"]) if is_proj and "proj_norm" in sub_info else sub_txt
        ref_empty = not ref_txt.strip()
        sub_empty = not sub_txt.strip()
        if ref_empty and sub_empty:
            print("MATCH: BOTH_EMPTY")
        elif ref_empty or sub_empty:
            print(f"MATCH: DIFFERENT (ref_empty={ref_empty}, sub_empty={sub_empty})")
        else:
            same = compare_text(
                ref_cmp,
                sub_cmp,
                rel_tol=0.0 if is_tscn else 1e-5,
                abs_tol=0.0 if is_tscn else 1e-9,
                tscn=is_tscn,
                strict_bytes=is_strict,
            )
            print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")

    # Emit per-side structured summaries (before preview truncation)
    if is_proj:
        if "project_name" in ref_info:
            print(f"PROJECT_NAME_REF: {ref_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_REF: {ref_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_REF: {ref_info['main_scene_loadable']}")
        if "project_name" in sub_info:
            print(f"PROJECT_NAME_SUB: {sub_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_SUB: {sub_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_SUB: {sub_info['main_scene_loadable']}")

    if "anim_map" in ref_info or "anim_map" in sub_info:
        rmap = ref_info.get("anim_map", {})
        smap = sub_info.get("anim_map", {})
        assert isinstance(rmap, dict) and isinstance(smap, dict)
        if "anim_map" in ref_info:
            print(f"ANIM_MAP_REF: {rmap}")
        if "anim_map" in sub_info:
            print(f"ANIM_MAP_SUB: {smap}")
        if "anim_map" in ref_info and "anim_map" in sub_info:
            print(f"ANIM_LENGTH_EXACT_MATCH: {_anim_maps_equal(rmap, smap)}")

    if "bus_layout" in ref_info or "bus_layout" in sub_info:
        if "bus_layout" in ref_info:
            print(f"BUS_LAYOUT_REF: {ref_info['bus_layout']}")
        if "bus_layout" in sub_info:
            print(f"BUS_LAYOUT_SUB: {sub_info['bus_layout']}")
        if "bus_layout" in ref_info and "bus_layout" in sub_info:
            bl_ok = bool(ref_info["bus_layout"]) and ref_info["bus_layout"] == sub_info["bus_layout"]
            print(f"BUS_LAYOUT_MATCH: {bl_ok}")

    if "shader_albedo" in ref_info or "shader_albedo" in sub_info:
        if "shader_albedo" in ref_info:
            print(f"SHADER_ALBEDO_REF: {ref_info['shader_albedo']}")
        if "shader_albedo" in sub_info:
            print(f"SHADER_ALBEDO_SUB: {sub_info['shader_albedo']}")

    if "gd_consts" in ref_info or "gd_consts" in sub_info:
        if "gd_consts" in ref_info:
            print(f"GD_CONSTS_REF: {ref_info['gd_consts']}")
        if "gd_consts" in sub_info:
            print(f"GD_CONSTS_SUB: {sub_info['gd_consts']}")

    if "nodes" in ref_info:
        print(f"NODES_REF: {ref_info['nodes']}")
    if "nodes" in sub_info:
        print(f"NODES_SUB: {sub_info['nodes']}")

    if sub_txt is not None and ref_txt is not None:
        ref_cmp = str(ref_info["proj_norm"]) if is_proj and "proj_norm" in ref_info else ref_txt
        sub_cmp = str(sub_info["proj_norm"]) if is_proj and "proj_norm" in sub_info else sub_txt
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
