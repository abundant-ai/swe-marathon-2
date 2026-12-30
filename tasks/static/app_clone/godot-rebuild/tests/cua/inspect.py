#!/usr/bin/env python3
"""Safe text file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular strictly valid UTF-8 text file inside /cua/sub and /cua/ref without following
symlinks, compares them with format-appropriate rules (byte-exact for .gd/.gdshader, exact
Decimal numbers for .tscn/.tres, Godot-compatible section/override parsing for project.godot),
and emits structured semantic summaries (nodes/offsets, AnimationLibrary-resolved lengths,
SubResource-linked audio bus effects, main_scene target, project name, shader ALBEDO) before
any preview truncation.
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
_NODE_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_LEN_LINE_RE = re.compile(r"(?m)^length\s*=\s*([+-]?\d+(?:\.\d+)?)\s*$")
_ANIM_DATA_ENTRY_RE = re.compile(r'&?"([^"]*)"\s*:\s*SubResource\("([^"]+)"\)')
_PLAYER_LIB_PROP_RE = re.compile(r'(?m)^libraries/@"[^"]*"\s*=\s*SubResource\("([^"]+)"\)')
_BUS_NAME_RE = re.compile(r'(?m)^bus/(\d+)/name\s*=\s*&?"([^"]*)"')
_BUS_EFF_REF_RE = re.compile(r'(?m)^bus/(\d+)/effect/(\d+)/effect\s*=\s*SubResource\("([^"]+)"\)')
_BUS_EFF_EN_RE = re.compile(r"(?m)^bus/(\d+)/effect/(\d+)/enabled\s*=\s*(true|false)")
_ALBEDO_RE = re.compile(r"(?m)^\s*ALBEDO\s*=\s*([^;\n]+);")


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


def _parse_sections(text: str) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    hdr = ""
    body: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if hdr or body:
                sections.append((hdr, body))
            hdr = s
            body = []
        else:
            body.append(line)
    if hdr or body:
        sections.append((hdr, body))
    return sections


def _parse_project_application(root: Path, rel: str, proj_txt: str) -> tuple[str | None, str | None, str]:
    """Parse effective [application] config/name & run/main_scene (last-assignment-wins, whitespace-tolerant)."""
    app_name: str | None = None
    main_raw: str | None = None
    in_app = False
    clean_lines: list[str] = []
    for line in proj_txt.splitlines():
        st = line.strip()
        if st.startswith(";"):
            continue
        if st.startswith("[") and st.endswith("]"):
            in_app = st == "[application]"
        elif in_app and "=" in st:
            k, _, v = st.partition("=")
            k = k.strip()
            v = v.strip()
            if v.startswith('"') and v.endswith('"') and len(v) >= 2:
                v_unq = v[1:-1]
                if k == "config/name":
                    app_name = v_unq
                elif k == "run/main_scene":
                    main_raw = v_unq
        clean_lines.append(line)

    resolved: str | None = None
    proj_dir = Path(rel).parent
    if main_raw is not None:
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
                            break
            except OSError:
                pass
            if resolved is None:
                resolved = f"UNRESOLVED({main_raw})"
        elif main_raw.startswith("res://"):
            target_rel = main_raw.removeprefix("res://")
            _, err = _read_safe(root, str(proj_dir / target_rel))
            resolved = main_raw if err is None else f"MISSING({main_raw})"
        else:
            resolved = main_raw

    norm_lines: list[str] = []
    in_app2 = False
    for line in clean_lines:
        st = line.strip()
        if st.startswith("[") and st.endswith("]"):
            in_app2 = st == "[application]"
            norm_lines.append(st)
            continue
        if in_app2 and "=" in st:
            k, _, v = st.partition("=")
            k = k.strip()
            v = v.strip()
            if k == "run/main_scene" and resolved is not None and not resolved.startswith(("UNRESOLVED(", "MISSING(")):
                norm_lines.append(f'run/main_scene="{resolved}"')
                continue
            norm_lines.append(f"{k}={v}")
            continue
        norm_lines.append(line.rstrip())
    return app_name, resolved, "\n".join(norm_lines)


def _summarize_nodes(tscn_txt: str) -> str:
    """Summarize all [node ...] entries with effective Control offsets and derived Size."""
    items: list[str] = []
    for hdr, body in _parse_sections(tscn_txt):
        if not hdr.startswith("[node "):
            continue
        attrs = dict(_NODE_ATTR_RE.findall(hdr))
        name = attrs.get("name", "?")
        ntype = attrs.get("type", "?")
        parent = attrs.get("parent", "<root>")
        props: dict[str, str] = {}
        for line in body:
            st = line.strip()
            if not st or st.startswith(";"):
                continue
            if "=" in st:
                k, _, v = st.partition("=")
                props[k.strip()] = v.strip()
        off_keys = ("offset_left", "offset_top", "offset_right", "offset_bottom")
        if any(k in props for k in off_keys):
            try:
                ol = Decimal(props.get("offset_left", "0"))
                ot = Decimal(props.get("offset_top", "0"))
                or_ = Decimal(props.get("offset_right", "0"))
                ob = Decimal(props.get("offset_bottom", "0"))
                items.append(f"{name}:{ntype}(parent={parent},off=({ol},{ot},{or_},{ob}),size=({or_-ol},{ob-ot}))")
            except InvalidOperation:
                items.append(f"{name}:{ntype}(parent={parent},off=INVALID)")
        else:
            items.append(f"{name}:{ntype}(parent={parent})")
    return "; ".join(items)


def _extract_named_animations(tscn_txt: str) -> dict[str, str]:
    """Resolve AnimationPlayer -> AnimationLibrary -> named Animation effective lengths (default 1.0)."""
    sub_types: dict[str, str] = {}
    sub_bodies: dict[str, str] = {}
    player_libs: set[str] = set()
    for hdr, body in _parse_sections(tscn_txt):
        btxt = "\n".join(body)
        m = _SUB_HDR_RE.match(hdr)
        if m:
            sub_types[m.group(2)] = m.group(1)
            sub_bodies[m.group(2)] = btxt
            continue
        m2 = _SUB_HDR_ALT_RE.match(hdr)
        if m2:
            sub_types[m2.group(1)] = m2.group(2)
            sub_bodies[m2.group(1)] = btxt
            continue
        if hdr.startswith("[node ") and 'type="AnimationPlayer"' in hdr:
            for _, sid in _ANIM_DATA_ENTRY_RE.findall(btxt):
                player_libs.add(sid)
            for sid in _PLAYER_LIB_PROP_RE.findall(btxt):
                player_libs.add(sid)

    result: dict[str, str] = {}
    lib_ids = [sid for sid, stype in sub_types.items() if stype == "AnimationLibrary"]
    if player_libs:
        lib_ids = [sid for sid in lib_ids if sid in player_libs]
    for lid in lib_ids:
        for aname, asid in _ANIM_DATA_ENTRY_RE.findall(sub_bodies.get(lid, "")):
            if sub_types.get(asid) != "Animation":
                result[aname] = f"UNRESOLVED({asid})"
                continue
            lm = _LEN_LINE_RE.search(sub_bodies.get(asid, ""))
            result[aname] = lm.group(1) if lm else "1.0"
    return result


def _anim_maps_equal(a: dict[str, str], b: dict[str, str]) -> bool:
    if not a or set(a.keys()) != set(b.keys()):
        return False
    try:
        return all(Decimal(a[k]) == Decimal(b[k]) for k in a)
    except InvalidOperation:
        return False


def _summarize_bus_layout(tres_txt: str) -> str:
    """Resolve bus names and each bus's SubResource-linked AudioEffect type + enabled flag."""
    sub_types: dict[str, str] = {}
    for hdr, _ in _parse_sections(tres_txt):
        m = _SUB_HDR_RE.match(hdr)
        if m:
            sub_types[m.group(2)] = m.group(1)
        else:
            m2 = _SUB_HDR_ALT_RE.match(hdr)
            if m2:
                sub_types[m2.group(1)] = m2.group(2)
    buses = dict(_BUS_NAME_RE.findall(tres_txt))
    eff_refs: dict[tuple[str, str], str] = {(b, e): sid for b, e, sid in _BUS_EFF_REF_RE.findall(tres_txt)}
    eff_ens: dict[tuple[str, str], str] = {(b, e): en for b, e, en in _BUS_EFF_EN_RE.findall(tres_txt)}
    parts: list[str] = []
    all_b = sorted(set(buses.keys()) | {b for b, _ in eff_refs} | {b for b, _ in eff_ens}, key=int)
    for b in all_b:
        bname = buses.get(b, "Master" if b == "0" else f"BUS_{b}")
        slots = sorted({e for bb, e in set(eff_refs) | set(eff_ens) if bb == b}, key=int)
        slist: list[str] = []
        for e in slots:
            sid = eff_refs.get((b, e))
            etype = sub_types.get(sid, f"UNRESOLVED({sid})") if sid else "MISSING_EFFECT_REF"
            en = eff_ens.get((b, e), "missing")
            slist.append(f"eff{e}:{etype}(enabled={en})")
        parts.append(f"{b}:{bname}[{','.join(slist)}]")
    return "; ".join(parts)


def _emit_side_summaries(label: str, root: Path, rel: str, txt: str) -> dict[str, object]:
    info: dict[str, object] = {}
    is_tscn = rel.endswith(".tscn")
    is_proj = Path(rel).name == "project.godot"
    is_bus = rel.endswith("default_bus_layout.tres")
    is_shader = rel.endswith(".gdshader")
    if is_proj:
        app_name, ms, norm = _parse_project_application(root, rel, txt)
        print(f"PROJECT_NAME_{label}: {app_name}")
        print(f"MAIN_SCENE_RESOLVED_{label}: {ms}")
        info["proj_norm"] = norm
    if is_tscn:
        print(f"NODES_{label}: {_summarize_nodes(txt)}")
        amap = _extract_named_animations(txt)
        if amap:
            print(f"ANIM_MAP_{label}: {amap}")
            info["anim_map"] = amap
    if is_bus:
        print(f"BUS_LAYOUT_{label}: {_summarize_bus_layout(txt)}")
    if is_shader:
        albedos = [m.group(1).strip() for m in _ALBEDO_RE.finditer(txt)]
        print(f"SHADER_ALBEDO_{label}: {albedos}")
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
    ref_info = _emit_side_summaries("REF", REF_ROOT, rel, ref_txt) if ref_txt is not None else {}
    sub_info = _emit_side_summaries("SUB", SUB_ROOT, rel, sub_txt) if sub_txt is not None else {}
    if ref_err is not None or sub_err is not None:
        print("MATCH: MISSING_OR_UNREADABLE")
    if sub_txt is not None and ref_txt is not None:
        is_tscn = rel.endswith((".tscn", ".tres"))
        is_strict = rel.endswith((".gd", ".gdshader"))
        is_proj = Path(rel).name == "project.godot"
        ref_cmp = str(ref_info["proj_norm"]) if is_proj and "proj_norm" in ref_info else ref_txt
        sub_cmp = str(sub_info["proj_norm"]) if is_proj and "proj_norm" in sub_info else sub_txt
        if "anim_map" in ref_info or "anim_map" in sub_info:
            rmap = ref_info.get("anim_map", {})
            smap = sub_info.get("anim_map", {})
            assert isinstance(rmap, dict) and isinstance(smap, dict)
            print(f"ANIM_LENGTH_EXACT_MATCH: {_anim_maps_equal(rmap, smap)}")
        ref_empty = not ref_txt.strip()
        sub_empty = not sub_txt.strip()
        if ref_empty and sub_empty:
            print("MATCH: BOTH_EMPTY")
        elif ref_empty or sub_empty:
            print(f"MATCH: DIFFERENT (ref_empty={ref_empty}, sub_empty={sub_empty})")
        else:
            # Strict byte equality for .gd/.gdshader; exact numeric equality (0 tolerance, 2==2.0) for .tscn/.tres
            same = compare_text(
                ref_cmp,
                sub_cmp,
                rel_tol=0.0 if is_tscn else 1e-5,
                abs_tol=0.0 if is_tscn else 1e-9,
                tscn=is_tscn,
                strict_bytes=is_strict,
            )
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
