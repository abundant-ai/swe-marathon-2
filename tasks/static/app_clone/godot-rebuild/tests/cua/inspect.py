#!/usr/bin/env python3
"""Safe text file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular strictly valid UTF-8 text file inside /cua/sub and /cua/ref without following
symlinks. When stock Godot (/opt/gold/bin/godot) is present, runs an isolated UID-10006
stockprobe inspection (private net+mount namespaces, neutralized .gd stubs for scene loads,
and non-executing --check-only for .gd syntax validation) to report ground-truth Godot semantics:
project.godot decoding + override.cfg detection + canonical scene loadability, AudioBusLayout
via AudioServer, post-layout Control geometry/scale/rendered-bounds, Node3D transform/basis,
AnimationPlayer owner/exact-float32-length/track-paths/key-times/values, and PackedScene
instance/script links. Never falls back to text heuristics when stock Godot rejects a file;
falls back to pure-Python helpers only when /opt/gold/bin/godot is absent (host unit tests).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import stat
import struct
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

_HERE_DIR = str(Path(__file__).resolve().parent)
sys.path = [p for p in sys.path if p != _HERE_DIR]
sys.path.insert(0, "/tests")
from verifier.compare import compare_text, normalize_tscn

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
SEED_ROOT = Path("/cua/projects")
PARAMS_PATHS = (Path("/cua/priv/params.json"), Path("/logs/verifier/ux/params.json"), SEED_ROOT / "params.json")
GOLD_BIN = Path("/opt/gold/bin/godot")
MAX_BYTES = 128 * 1024

_SCENE_UID_RE = re.compile(r'\[gd_scene\b[^\n]*\buid\s*=\s*"(uid://[a-z0-9]+)"')
_SUB_HDR_RE = re.compile(r'^\[sub_resource\b[^\n]*\btype\s*=\s*"([^"]+)"[^\n]*\bid\s*=\s*"([^"]+)"')
_SUB_HDR_ALT_RE = re.compile(r'^\[sub_resource\b[^\n]*\bid\s*=\s*"([^"]+)"[^\n]*\btype\s*=\s*"([^"]+)"')
_EXT_HDR_RE = re.compile(r'^\[ext_resource\b[^\n]*\]$')
_NODE_ATTR_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_SUB_REF_EXACT_RE = re.compile(r'^SubResource\(\s*"([^"]+)"\s*\)$')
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
_GD_EXTENDS_RE = re.compile(r"(?m)^\s*extends\s+([A-Za-z_][A-Za-z0-9_]*)")
_ESC_RE = re.compile(r'\\(u[0-9a-fA-F]{4}|U[0-9a-fA-F]{6}|[nrt"\\])')
_PARSE_ERR_RE = re.compile(
    r"(?:Parse Error|Error loading resource|Couldn't load file|Unexpected |Expected |ERROR: Failed loading resource)"
)
_ANIM_TRACK_TYPE_NAMES = {
    0: "value",
    1: "position_3d",
    2: "rotation_3d",
    3: "scale_3d",
    4: "blend_shape",
    5: "method",
    6: "bezier",
    7: "audio",
    8: "animation",
}

_CUA_STOCK_INSPECT_GD = r'''extends SceneTree

var _pending_inst: Node = null
var _frames: int = 0
var _done: bool = false

func _walk_nodes(n: Node, root_n: Node, out: Array, anims: Dictionary) -> void:
	var par = "<root>" if n == root_n else (
		"." if n.get_parent() == root_n else str(root_n.get_path_to(n.get_parent()))
	)
	var item := {
		"name": str(n.name),
		"type": n.get_class(),
		"parent": par,
	}
	if n != root_n and n.scene_file_path != "":
		item["instance"] = n.scene_file_path
	var scr = n.get_script()
	if scr is Script and scr.resource_path != "":
		item["script"] = scr.resource_path
	if n is Control:
		item["off"] = [n.offset_left, n.offset_top, n.offset_right, n.offset_bottom]
		item["pos"] = [n.position.x, n.position.y]
		item["gpos"] = [n.global_position.x, n.global_position.y]
		item["size"] = [n.size.x, n.size.y]
		item["anchors"] = [n.anchor_left, n.anchor_top, n.anchor_right, n.anchor_bottom]
		item["scale"] = [n.scale.x, n.scale.y]
		item["rot"] = n.rotation
		var xf: Transform2D = n.get_global_transform_with_canvas()
		var c0: Vector2 = xf * Vector2.ZERO
		var c1: Vector2 = xf * Vector2(n.size.x, 0.0)
		var c2: Vector2 = xf * Vector2(0.0, n.size.y)
		var c3: Vector2 = xf * n.size
		var min_x = minf(minf(c0.x, c1.x), minf(c2.x, c3.x))
		var max_x = maxf(maxf(c0.x, c1.x), maxf(c2.x, c3.x))
		var min_y = minf(minf(c0.y, c1.y), minf(c2.y, c3.y))
		var max_y = maxf(maxf(c0.y, c1.y), maxf(c2.y, c3.y))
		item["rpos"] = [min_x, min_y]
		item["rsize"] = [max_x - min_x, max_y - min_y]
		if n.top_level:
			item["top_level"] = true
	elif n is Node3D:
		item["pos3"] = [n.position.x, n.position.y, n.position.z]
		item["scale3"] = [n.scale.x, n.scale.y, n.scale.z]
		item["rot3"] = [n.rotation.x, n.rotation.y, n.rotation.z]
		var b: Basis = n.basis
		item["basis3"] = [
			b.x.x, b.x.y, b.x.z,
			b.y.x, b.y.y, b.y.z,
			b.z.x, b.z.y, b.z.z,
		]
	if n is AnimationPlayer:
		var ap_path = str(root_n.name) if n == root_n else "%s/%s" % [str(root_n.name), str(root_n.get_path_to(n))]
		var amap := {}
		var names = Array(n.get_animation_list())
		names.sort()
		for an in names:
			var a: Animation = n.get_animation(an)
			var tracks := []
			for ti in range(a.get_track_count()):
				var ttimes := []
				var tvals := []
				for ki in range(a.track_get_key_count(ti)):
					ttimes.append(a.track_get_key_time(ti, ki))
					var kv = a.track_get_key_value(ti, ki)
					if kv is Vector2:
						tvals.append([kv.x, kv.y])
					elif kv is Vector3:
						tvals.append([kv.x, kv.y, kv.z])
					else:
						tvals.append(str(kv))
				tracks.append({
					"path": str(a.track_get_path(ti)),
					"type": a.track_get_type(ti),
					"times": ttimes,
					"vals": tvals,
				})
			amap[str(an)] = {"len": a.length, "tracks": tracks}
		anims[ap_path] = amap
	out.append(item)
	for c in n.get_children():
		_walk_nodes(c, root_n, out, anims)

func _header_uid_matches(txt: String, want_uid: String) -> bool:
	for raw_line in txt.split("\n"):
		var s = raw_line.strip_edges()
		if s == "" or s.begins_with(";"):
			continue
		if not s.begins_with("[gd_scene") or not s.ends_with("]"):
			return false
		var p = s.find("uid")
		while p != -1:
			var rest = s.substr(p + 3).strip_edges()
			if rest.begins_with("="):
				rest = rest.substr(1).strip_edges()
				if rest.begins_with('"' + want_uid + '"'):
					return true
			p = s.find("uid", p + 3)
		return false
	return false

func _find_uid_scene(dir_path: String, want_uid: String) -> String:
	var da = DirAccess.open(dir_path)
	if da == null:
		return ""
	da.list_dir_begin()
	var fn = da.get_next()
	while fn != "":
		if not fn.begins_with("."):
			var full = (dir_path.rstrip("/") + "/" + fn) if dir_path != "res://" else ("res://" + fn)
			if da.current_is_dir():
				var sub_r = _find_uid_scene(full, want_uid)
				if sub_r != "":
					da.list_dir_end()
					return sub_r
			elif fn.ends_with(".tscn"):
				var txt = FileAccess.get_file_as_string(full)
				if _header_uid_matches(txt, want_uid):
					da.list_dir_end()
					return full
		fn = da.get_next()
	da.list_dir_end()
	return ""

func _resolve_main_scene(mv) -> Dictionary:
	if not (mv is String or mv is StringName):
		return {"resolved": "INVALID(%s)" % str(mv), "loadable": false}
	var ms = str(mv)
	if ms == "":
		return {"resolved": null, "loadable": false}
	var resolved = ms
	if ms.begins_with("uid://"):
		var uid_id = ResourceUID.text_to_id(ms)
		if uid_id != ResourceUID.INVALID_ID and ResourceUID.has_id(uid_id):
			resolved = ResourceUID.get_id_path(uid_id)
		else:
			var scanned = _find_uid_scene("res://", ms)
			resolved = scanned if scanned != "" else ("UNRESOLVED(%s)" % ms)
	var loadable = false
	if resolved.begins_with("res://"):
		if not FileAccess.file_exists(resolved):
			resolved = "MISSING(%s)" % resolved
		else:
			var ps = ResourceLoader.load(resolved, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
			if ps is PackedScene:
				var inst = ps.instantiate()
				if inst != null:
					loadable = true
					if ps.resource_path != "":
						resolved = ps.resource_path
					inst.free()
	return {"resolved": resolved, "loadable": loadable}

func _initialize() -> void:
	var args = OS.get_cmdline_user_args()
	if args.size() < 2:
		_done = true
		quit(2)
		return
	var kind = args[0]
	var rel = args[1]
	var res_out := {}
	if kind == "project":
		var cf = ConfigFile.new()
		var err = cf.load("res://project.godot")
		var ov_present = FileAccess.file_exists("res://override.cfg")
		var ov_valid = true
		if ov_present:
			var ocf = ConfigFile.new()
			ov_valid = (ocf.load("res://override.cfg") == OK)
		res_out["override_cfg"] = ov_present
		res_out["config_valid"] = (err == OK) and ov_valid
		res_out["ok"] = (err == OK) and ov_valid
		if err == OK and ov_valid:
			var eff_name = null
			if ov_present and ProjectSettings.has_setting("application/config/name"):
				var pnv = ProjectSettings.get_setting("application/config/name")
				eff_name = str(pnv) if (pnv is String or pnv is StringName) else ("INVALID(%s)" % str(pnv))
			elif cf.has_section_key("application", "config/name"):
				var nv = cf.get_value("application", "config/name")
				eff_name = str(nv) if (nv is String or nv is StringName) else ("INVALID(%s)" % str(nv))
			res_out["project_name"] = eff_name
			var has_ms = false
			var mv = null
			if ov_present and ProjectSettings.has_setting("application/run/main_scene"):
				mv = ProjectSettings.get_setting("application/run/main_scene")
				has_ms = true
			elif cf.has_section_key("application", "run/main_scene"):
				mv = cf.get_value("application", "run/main_scene")
				has_ms = true
			if has_ms:
				var rr = _resolve_main_scene(mv)
				res_out["main_scene"] = rr["resolved"]
				res_out["main_scene_loadable"] = rr["loadable"]
			else:
				res_out["main_scene"] = null
				res_out["main_scene_loadable"] = false
		else:
			res_out["project_name"] = "INVALID_CONFIG"
			res_out["main_scene"] = "INVALID_CONFIG"
			res_out["main_scene_loadable"] = false
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "bus":
		var r = ResourceLoader.load("res://" + rel, "", ResourceLoader.CACHE_MODE_IGNORE)
		if r is AudioBusLayout:
			AudioServer.set_bus_layout(r)
			res_out["ok"] = true
			var parts: Array[String] = []
			for bi in range(AudioServer.bus_count):
				var bname = str(AudioServer.get_bus_name(bi))
				var effs: Array[String] = []
				for ei in range(AudioServer.get_bus_effect_count(bi)):
					var ef = AudioServer.get_bus_effect(bi, ei)
					var ec = ef.get_class() if ef != null else "NULL"
					var en = "true" if AudioServer.is_bus_effect_enabled(bi, ei) else "false"
					effs.append("eff%d:%s(enabled=%s)" % [ei, ec, en])
				if bi == 0 and bname == "Master" and effs.is_empty():
					continue
				parts.append("%d:%s[%s]" % [bi, bname, ",".join(effs)])
			res_out["bus_layout"] = "; ".join(parts)
		else:
			res_out["ok"] = false
			res_out["bus_layout"] = "INVALID_ROOT(%s)" % (r.get_class() if r != null else "null")
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "tscn":
		var ps = ResourceLoader.load("res://" + rel, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
		if ps is PackedScene:
			var inst = ps.instantiate()
			if inst != null:
				root.add_child(inst)
				_pending_inst = inst
				return
		res_out["ok"] = false
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	else:
		res_out["ok"] = false
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)

func _process(_delta: float) -> bool:
	if _done:
		return true
	if _pending_inst != null:
		_frames += 1
		if _frames < 2:
			return false
		var nodes := []
		var anims := {}
		_walk_nodes(_pending_inst, _pending_inst, nodes, anims)
		var res_out := {"ok": true, "nodes": nodes, "anims": anims}
		root.remove_child(_pending_inst)
		_pending_inst.free()
		_pending_inst = null
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
		return true
	_done = true
	quit(0)
	return true
'''


def _to_f32(v: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(v)))[0]


def _fmt_f32(v: object) -> str:
    if isinstance(v, str):
        return v
    if not isinstance(v, (int, float)):
        return str(v)
    fv = float(v)
    if math.isnan(fv) or math.isinf(fv):
        return str(fv)
    try:
        f32 = _to_f32(fv)
    except OverflowError:
        return str(fv)
    if f32 == 0.0:
        return "0"
    if f32 == int(f32) and abs(f32) < 1e15:
        return str(int(f32))
    for p in range(1, 10):
        s = f"{f32:.{p}g}"
        try:
            if _to_f32(float(s)) == f32:
                return s
        except (ValueError, OverflowError):
            continue
    return f"{f32:.9g}"


def _read_bytes_safe(root: Path, rel: str) -> tuple[bytes | None, str | None]:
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
        return b"".join(chunks), None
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


def _read_safe(root: Path, rel: str) -> tuple[str | None, str | None]:
    raw, err = _read_bytes_safe(root, rel)
    if err is not None or raw is None:
        return None, err
    if b"\x00" in raw:
        return None, "binary file not supported by text inspector"
    try:
        return raw.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "non-UTF-8 binary file not supported by text inspector"


def _load_params() -> dict[str, str]:
    for cand in PARAMS_PATHS:
        try:
            if cand.is_symlink() or not cand.is_file():
                continue
            data = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except (OSError, ValueError):
            continue
    return {}


def _expected_target_bytes(rel: str, params: dict[str, str]) -> bytes | None:
    seed_raw, seed_err = _read_bytes_safe(SEED_ROOT, rel)
    if seed_err is not None or seed_raw is None:
        return None
    if rel == "demo_2d/main.gd":
        init_s = params.get("init_score")
        target_s = params.get("script_val")
        if not init_s or not target_s:
            return None
        needle = f"const SCORE_VALUE := {init_s}".encode()
        repl = f"const SCORE_VALUE := {target_s}".encode()
        if needle not in seed_raw:
            return None
        return seed_raw.replace(needle, repl, 1)
    if rel == "demo_shader/cube.gdshader":
        rgb = params.get("shader_rgb")
        if not rgb:
            return None
        needle = b"vec3(0.85, 0.15, 0.15)"
        if needle not in seed_raw:
            return None
        return seed_raw.replace(needle, rgb.encode(), 1)
    return None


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


def _unescape_godot_string(s: str) -> str:
    def _rep(m: re.Match[str]) -> str:
        tok = m.group(1)
        if tok == "n":
            return "\n"
        if tok == "r":
            return "\r"
        if tok == "t":
            return "\t"
        if tok in ('"', "\\"):
            return tok
        if tok.startswith(("u", "U")):
            try:
                return chr(int(tok[1:], 16))
            except ValueError:
                return m.group(0)
        return m.group(0)

    return _ESC_RE.sub(_rep, s)


def _parse_godot_string(val: str) -> str | None:
    """Parse & unescape a Godot String ("...") or StringName (&"...") literal."""
    s = val.strip()
    if s.startswith('&"') and s.endswith('"') and len(s) >= 3:
        s = s[1:]
    if not (s.startswith('"') and s.endswith('"') and len(s) >= 2):
        return None
    inner = s[1:-1]
    escaped = False
    for ch in inner:
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == '"':
            return None
    return _unescape_godot_string(inner)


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


def _fmt_dec(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return "0" if s == "-0" else s


def _extract_gd_base(gd_txt: str) -> str:
    """Extract top-level GDScript `extends <Base>` ignoring comments and string literals."""
    in_triple: str | None = None
    for raw_line in gd_txt.splitlines():
        line = raw_line
        if in_triple is not None:
            end_i = line.find(in_triple)
            if end_i == -1:
                continue
            line = line[end_i + 3 :]
            in_triple = None
        # Strip inline # comment outside quotes and track multiline triple quotes
        out_chars: list[str] = []
        i = 0
        n = len(line)
        in_q: str | None = None
        esc = False
        while i < n:
            ch = line[i]
            if in_q is not None:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == in_q:
                    in_q = None
                out_chars.append(ch)
                i += 1
                continue
            if line[i : i + 3] in ('"""', "'''"):
                in_triple = line[i : i + 3]
                end_j = line.find(in_triple, i + 3)
                if end_j != -1:
                    in_triple = None
                    i = end_j + 3
                    continue
                break
            if ch in ('"', "'"):
                in_q = ch
                out_chars.append(ch)
                i += 1
                continue
            if ch == "#":
                break
            out_chars.append(ch)
            i += 1
        cleaned = "".join(out_chars).strip()
        if not cleaned:
            continue
        m = re.match(r'^extends\s+(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z_][A-Za-z0-9_.]*))', cleaned)
        if m:
            return m.group(1) or m.group(2) or m.group(3)
    return "RefCounted"


def _copy_project_for_stock(src_proj: Path, dst_proj: Path, *, keep_gd_rel: str | None = None) -> None:
    """Copy regular files without following symlinks, neutralizing .gd scripts except optional keep_gd_rel."""
    for cur_root, dirs, fnames in os.walk(src_proj, followlinks=False):
        dirs[:] = [d for d in dirs if d != ".godot" and not (Path(cur_root) / d).is_symlink()]
        rel_dir = Path(cur_root).relative_to(src_proj)
        for fn in fnames:
            sp = Path(cur_root) / fn
            if sp.is_symlink() or not sp.is_file():
                continue
            rel_posix = (rel_dir / fn).as_posix()
            dp = dst_proj / rel_dir / fn
            dp.parent.mkdir(parents=True, exist_ok=True)
            if sp.suffix.lower() == ".gd" and rel_posix != keep_gd_rel:
                try:
                    txt = sp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    txt = ""
                base_cls = _extract_gd_base(txt)
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", base_cls):
                    base_cls = "Node"
                dp.write_text(f"extends {base_cls}\n", encoding="utf-8")
            else:
                shutil.copyfile(sp, dp)


def _stock_inspect_cua(root: Path, rel: str, kind: str) -> dict[str, object] | None:
    """Run isolated UID-10006 stock Godot to extract ground-truth semantics.

    Returns None ONLY when /opt/gold/bin/godot is unavailable (host unit tests).
    When stock Godot is present and parsing/probing fails, returns {"ok": False, ...}
    so callers never silently fall back to text heuristics.
    """
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return None
    try:
        from verifier import grade
    except ImportError:
        return None
    parts = Path(rel).parts
    if len(parts) < 2:
        return {"ok": False, "probe_error": "invalid relative path"}
    proj_name = parts[0]
    inner_rel = Path(*parts[1:]).as_posix()
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return {"ok": False, "probe_error": "missing project directory"}

    tmp = grade._mk_stock_tmp("cua-insp-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaInsp"\n')
        (proj / "_cua_inspect.gd").write_text(_CUA_STOCK_INSPECT_GD, encoding="utf-8")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            ["--headless", "--path", str(proj), "--script", "res://_cua_inspect.gd", "--", kind, inner_rel],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=25.0,
        )
        for line in r.stdout.splitlines():
            if line.startswith("CUA_JSON:"):
                parsed = json.loads(line[len("CUA_JSON:") :])
                if isinstance(parsed, dict):
                    if kind == "bus" and _PARSE_ERR_RE.search(r.stderr):
                        parsed["ok"] = False
                        parsed["bus_layout"] = "INVALID_PARSE_ERROR"
                    return parsed
        return {"ok": False, "probe_error": f"no CUA_JSON (rc={r.returncode})"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "probe_error": str(exc)[:120]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_check_gdscript(root: Path, rel: str) -> bool | None:
    """Run non-executing isolated UID-10006 stock Godot --check-only on a real .gd file."""
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return None
    try:
        from verifier import grade
    except ImportError:
        return None
    parts = Path(rel).parts
    if len(parts) < 2:
        return False
    proj_name = parts[0]
    inner_rel = Path(*parts[1:]).as_posix()
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False

    tmp = grade._mk_stock_tmp("cua-gdchk-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, keep_gd_rel=inner_rel)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaGdChk"\n')
        r = grade._run_stock_isolated(
            GOLD_BIN,
            ["--headless", "--path", str(proj), "--check-only", "--script", f"res://{inner_rel}"],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=20.0,
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _is_identity_basis(b: list[object]) -> bool:
    if len(b) != 9:
        return False
    expected = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    for got, exp in zip(b, expected):
        if not isinstance(got, (int, float)):
            return False
        if _to_f32(float(got)) != _to_f32(exp):
            return False
    return True


def _format_stock_node(nd: dict[str, object]) -> str:
    name = nd.get("name", "?")
    ntype = nd.get("type", "?")
    parent = nd.get("parent", "<root>")
    details: list[str] = [f"parent={parent}"]
    if "instance" in nd:
        details.append(f"instance={nd['instance']}")
        ntype = "Instance"
    if "script" in nd:
        details.append(f"script={nd['script']}")
    if "off" in nd:
        off = nd["off"]
        size = nd["size"]
        gpos = nd["gpos"]
        anc = nd["anchors"]
        assert isinstance(off, list) and isinstance(size, list) and isinstance(gpos, list) and isinstance(anc, list)
        details.append(f"off=({','.join(_fmt_f32(x) for x in off)})")
        details.append(f"size=({','.join(_fmt_f32(x) for x in size)})")
        details.append(f"eff_size=({','.join(_fmt_f32(x) for x in size)})")
        details.append(f"gpos=({','.join(_fmt_f32(x) for x in gpos)})")
        if "scale" in nd and isinstance(nd["scale"], list):
            details.append(f"scale=({','.join(_fmt_f32(x) for x in nd['scale'])})")
        if "rsize" in nd and isinstance(nd["rsize"], list):
            details.append(f"rsize=({','.join(_fmt_f32(x) for x in nd['rsize'])})")
        if "rot" in nd and isinstance(nd["rot"], (int, float)) and _to_f32(float(nd["rot"])) != 0.0:
            details.append(f"rot={_fmt_f32(nd['rot'])}")
        details.append(f"anchors=({','.join(_fmt_f32(x) for x in anc)})")
    if nd.get("top_level"):
        details.append("top_level=true")
    if "pos3" in nd:
        p3 = nd["pos3"]
        assert isinstance(p3, list)
        details.append(f"pos3=({','.join(_fmt_f32(x) for x in p3)})")
        if "scale3" in nd and isinstance(nd["scale3"], list):
            details.append(f"scale3=({','.join(_fmt_f32(x) for x in nd['scale3'])})")
        if "basis3" in nd and isinstance(nd["basis3"], list):
            b = nd["basis3"]
            if _is_identity_basis(b):
                details.append("basis=IDENTITY")
            elif len(b) == 9:
                bx = ",".join(_fmt_f32(x) for x in b[0:3])
                by = ",".join(_fmt_f32(x) for x in b[3:6])
                bz = ",".join(_fmt_f32(x) for x in b[6:9])
                details.append(f"basis=(({bx}),({by}),({bz}))")
    return f"{name}:{ntype}({','.join(details)})"


def _is_key_node_dict(nd: dict[str, object]) -> bool:
    ntype = str(nd.get("type", ""))
    return (
        nd.get("parent") == "<root>"
        or "instance" in nd
        or "script" in nd
        or ntype in ("ColorRect", "Label", "AnimationPlayer", "MeshInstance3D", "Camera3D")
    )


def _target_names_for_scene(rel: str, params: dict[str, str]) -> set[str]:
    names: set[str] = set()
    if rel == "demo_2d/main.tscn":
        names.update({"Main", "Box", "Title", "AltMain"})
        for k in ("added_node", "dup_name"):
            if params.get(k):
                names.add(params[k])
    elif rel == "demo_3d/scene3d.tscn":
        names.update({"Scene3D", "Cube"})
    elif rel == "demo_anim/anim_scene.tscn":
        names.update({"AnimRoot", "Mover", "AnimPlayer"})
    elif rel.startswith("demo_empty/") and params.get("first_node"):
        names.add(params["first_node"])
    return names


def _select_target_nodes(
    rel: str, nodes: list[dict[str, object]], params: dict[str, str]
) -> str:
    want = _target_names_for_scene(rel, params)
    picked: list[str] = []
    for nd in nodes:
        name = str(nd.get("name", ""))
        if nd.get("parent") == "<root>" or name in want:
            picked.append(_format_stock_node(nd))
            if len(picked) >= 8:
                break
    return "; ".join(picked)


def _is_loadable_tscn_fallback(root: Path, rel: str) -> bool:
    txt, err = _read_safe(root, rel)
    if err is not None or not txt:
        return False
    for raw_line in txt.splitlines():
        s = _strip_godot_comment(raw_line).strip()
        if not s:
            continue
        return s.startswith("[gd_scene") and s.endswith("]")
    return False


def _header_uid_from_tscn(txt: str) -> str | None:
    """Return the uid:// from ONLY the first non-empty non-comment [gd_scene ...] header line."""
    for raw_line in txt.splitlines():
        s = raw_line.strip()
        if not s or s.startswith(";"):
            continue
        if not (s.startswith("[gd_scene") and s.endswith("]")):
            return None
        m = _SCENE_UID_RE.search(s)
        return m.group(1) if m else None
    return None


def _canonical_res_path(path_str: str) -> str:
    if not path_str.startswith("res://"):
        return path_str
    rest = path_str.removeprefix("res://")
    norm = posixpath.normpath(rest)
    if norm == ".":
        return "res://"
    return f"res://{norm.lstrip('/')}"


def _parse_project_application_fallback(
    root: Path, rel: str, proj_txt: str
) -> tuple[str | None, str | None, bool, str, bool]:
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
    ov_present = (root / proj_dir / "override.cfg").exists()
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
                    if err is None and hdr_txt and _header_uid_from_tscn(hdr_txt) == main_raw:
                        resolved = f"res://{rel_to_proj}"
                        loadable = _is_loadable_tscn_fallback(root, str(proj_dir / rel_to_proj))
                        break
            except OSError:
                pass
            if resolved is None:
                resolved = f"UNRESOLVED({main_raw})"
        elif main_raw.startswith("res://"):
            canon = _canonical_res_path(main_raw)
            target_rel = canon.removeprefix("res://")
            _, err = _read_safe(root, str(proj_dir / target_rel))
            if err is None:
                resolved = canon
                loadable = _is_loadable_tscn_fallback(root, str(proj_dir / target_rel))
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
    return app_name, resolved, loadable, "\n".join(norm_lines), ov_present


def _summarize_nodes_fallback(tscn_txt: str, rel: str = "", params: dict[str, str] | None = None) -> tuple[str, str, str]:
    ext_paths: dict[str, str] = {}
    sections = _parse_sections(tscn_txt)
    for hdr, _ in sections:
        if _EXT_HDR_RE.match(hdr):
            attrs = dict(_NODE_ATTR_RE.findall(hdr))
            if "id" in attrs and "path" in attrs:
                ext_paths[attrs["id"]] = attrs["path"]

    want = _target_names_for_scene(rel, params or {}) if rel else set()
    all_items: list[str] = []
    key_items: list[str] = []
    target_items: list[str] = []
    for hdr, body in sections:
        if not hdr.startswith("[node "):
            continue
        attrs = dict(_NODE_ATTR_RE.findall(hdr))
        name = attrs.get("name", "?")
        has_inst = bool(re.search(r"\binstance\s*=", hdr))
        ntype = attrs.get("type", "Instance" if has_inst else "?")
        parent = attrs.get("parent", "<root>")
        props = _parse_section_props(body)

        details: list[str] = [f"parent={parent}"]
        inst_m = _EXT_REF_RE.search(hdr)
        if has_inst and inst_m:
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
        has_max = "custom_maximum_size" in props

        if has_off or has_anc or has_min or has_max:
            ol = _parse_godot_decimal(props.get("offset_left", "0"))
            ot = _parse_godot_decimal(props.get("offset_top", "0"))
            or_ = _parse_godot_decimal(props.get("offset_right", "0"))
            ob = _parse_godot_decimal(props.get("offset_bottom", "0"))
            if None in (ol, ot, or_, ob):
                details.append("off=INVALID")
            else:
                assert ol is not None and ot is not None and or_ is not None and ob is not None
                sw, sh = or_ - ol, ob - ot
                ew, eh = sw, sh
                details.append(f"off=({_fmt_dec(ol)},{_fmt_dec(ot)},{_fmt_dec(or_)},{_fmt_dec(ob)})")
                details.append(f"size=({_fmt_dec(sw)},{_fmt_dec(sh)})")
                if has_min:
                    mm = _VEC2_RE.match(props["custom_minimum_size"])
                    if mm:
                        mw, mh = _parse_godot_decimal(mm.group(1)), _parse_godot_decimal(mm.group(2))
                        if mw is not None and mh is not None:
                            ew, eh = max(ew, mw), max(eh, mh)
                            details.append(f"min=({_fmt_dec(mw)},{_fmt_dec(mh)})")
                if has_max:
                    xm = _VEC2_RE.match(props["custom_maximum_size"])
                    if xm:
                        xw, xh = _parse_godot_decimal(xm.group(1)), _parse_godot_decimal(xm.group(2))
                        if xw is not None and xh is not None:
                            if xw >= 0:
                                ew = min(ew, xw)
                            if xh >= 0:
                                eh = min(eh, xh)
                            details.append(f"max=({_fmt_dec(xw)},{_fmt_dec(xh)})")
                details.append(f"eff_size=({_fmt_dec(ew)},{_fmt_dec(eh)})")
                sx, sy = Decimal(1), Decimal(1)
                if "scale" in props:
                    sm2 = _VEC2_RE.match(props["scale"])
                    if sm2:
                        psx, psy = _parse_godot_decimal(sm2.group(1)), _parse_godot_decimal(sm2.group(2))
                        if psx is not None and psy is not None:
                            sx, sy = psx, psy
                details.append(f"scale=({_fmt_dec(sx)},{_fmt_dec(sy)})")
                details.append(f"rsize=({_fmt_dec(abs(ew * sx))},{_fmt_dec(abs(eh * sy))})")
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
        if props.get("top_level", "").strip().lower() == "true":
            details.append("top_level=true")
        entry = f"{name}:{ntype}({','.join(details)})"
        all_items.append(entry)
        if parent == "<root>" or has_inst or "script" in props or ntype in (
            "ColorRect", "Label", "AnimationPlayer", "MeshInstance3D", "Camera3D"
        ):
            key_items.append(entry)
        if (parent == "<root>" or name in want) and len(target_items) < 8:
            target_items.append(entry)
    return "; ".join(all_items), "; ".join(key_items), "; ".join(target_items)


def _extract_named_animations_fallback(tscn_txt: str) -> tuple[bool, dict[str, dict[str, dict[str, object]]]]:
    sub_types: dict[str, str] = {}
    sub_props: dict[str, dict[str, str]] = {}
    has_ap = False
    root_name = ""
    by_player: dict[str, dict[str, dict[str, object]]] = {}

    sections = _parse_sections(tscn_txt)
    for hdr, body in sections:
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
        if hdr.startswith("[node ") and not root_name:
            attrs = dict(_NODE_ATTR_RE.findall(hdr))
            if "parent" not in attrs:
                root_name = attrs.get("name", "Root")

    for hdr, body in sections:
        if not hdr.startswith("[node "):
            continue
        attrs = dict(_NODE_ATTR_RE.findall(hdr))
        if attrs.get("type") != "AnimationPlayer":
            continue
        has_ap = True
        props = _parse_section_props(body)
        ap_name = attrs.get("name", "AnimationPlayer")
        parent = attrs.get("parent", "")
        if not parent:
            ap_path = ap_name
        elif parent == ".":
            ap_path = f"{root_name}/{ap_name}" if root_name else ap_name
        else:
            ap_path = f"{root_name}/{parent}/{ap_name}" if root_name else f"{parent}/{ap_name}"

        lib_map: dict[str, str] = {}
        if "libraries" in props:
            for lib_name, sid in _DICT_SUB_ENTRY_RE.findall(props["libraries"]):
                lib_map[lib_name] = sid
        for pk, pv in props.items():
            lm = _LIB_PROP_RE.match(pk)
            if lm:
                lib_name = lm.group(1) if lm.group(1) is not None else (lm.group(2) or "")
                sm = _SUB_REF_EXACT_RE.match(pv.strip())
                if sm:
                    lib_map[lib_name] = sm.group(1)

        amap: dict[str, dict[str, object]] = {}
        for lib_name, lid in sorted(lib_map.items()):
            if sub_types.get(lid) != "AnimationLibrary":
                continue
            data_blob = sub_props.get(lid, {}).get("_data", "")
            for aname, asid in _DICT_SUB_ENTRY_RE.findall(data_blob):
                qname = f"{lib_name}/{aname}" if lib_name else aname
                if sub_types.get(asid) != "Animation":
                    continue
                aprops = sub_props.get(asid, {})
                if "length" in aprops:
                    ld = _parse_godot_decimal(aprops["length"])
                    lval: float | str = float(ld) if ld is not None else f"INVALID({aprops['length']})"
                else:
                    lval = 1.0
                amap[qname] = {"len": lval, "tracks": []}
        by_player[ap_path] = amap
    return has_ap, by_player


def _summarize_bus_layout_fallback(tres_txt: str) -> str:
    sections = _parse_sections(tres_txt)
    if not sections:
        return "INVALID_ROOT(empty)"
    root_hdr = sections[0][0]
    root_attrs = dict(_NODE_ATTR_RE.findall(root_hdr))
    if not root_hdr.startswith("[gd_resource ") or root_attrs.get("type") != "AudioBusLayout":
        return f"INVALID_ROOT({root_attrs.get('type', 'unknown')})"

    sub_types: dict[str, str] = {}
    res_props: dict[str, str] = {}
    for hdr, body in sections:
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

    buses: dict[int, str] = {}
    eff_refs: dict[tuple[int, int], str] = {}
    eff_ens: dict[tuple[int, int], str] = {}
    for k, v in res_props.items():
        mn = _BUS_NAME_KEY_RE.match(k)
        if mn:
            parsed = _parse_godot_string(v)
            buses[int(mn.group(1))] = parsed if parsed is not None else f"INVALID({v})"
            continue
        me = _BUS_EFF_KEY_RE.match(k)
        if me:
            sm = _SUB_REF_EXACT_RE.match(v.strip())
            eff_refs[(int(me.group(1)), int(me.group(2)))] = sm.group(1) if sm else f"INVALID({v})"
            continue
        men = _BUS_EN_KEY_RE.match(k)
        if men:
            eff_ens[(int(men.group(1)), int(men.group(2)))] = v.strip()

    parts: list[str] = []
    all_b = sorted(set(buses.keys()) | {b for b, _ in eff_refs} | {b for b, _ in eff_ens})
    for b in all_b:
        bname = buses.get(b, "Master" if b == 0 else f"BUS_{b}")
        slots = sorted({e for bb, e in set(eff_refs) | set(eff_ens) if bb == b})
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
        if b == 0 and bname == "Master" and not slist:
            continue
        parts.append(f"{b}:{bname}[{','.join(slist)}]")
    return "; ".join(parts)


def _anim_non_reset_names(amap: dict[str, dict[str, object]]) -> list[str]:
    names = [k for k in amap if k != "RESET" and not k.endswith("/RESET")]
    return names if names else list(amap.keys())


def _anim_players_equal(
    ref_aps: dict[str, dict[str, dict[str, object]]],
    sub_aps: dict[str, dict[str, dict[str, object]]],
) -> bool:
    """Compare non-RESET animation lengths per player with exact float32 equality."""
    if not ref_aps:
        return False
    for ap_path, ramap in ref_aps.items():
        samap = sub_aps.get(ap_path)
        if not ramap or not isinstance(samap, dict):
            return False
        for aname in _anim_non_reset_names(ramap):
            rmeta = ramap.get(aname)
            smeta = samap.get(aname)
            if not isinstance(rmeta, dict) or not isinstance(smeta, dict):
                return False
            rl, sl = rmeta.get("len"), smeta.get("len")
            if not isinstance(rl, (int, float)) or not isinstance(sl, (int, float)):
                return False
            if _to_f32(float(rl)) != _to_f32(float(sl)):
                return False
    return True


def _format_anim_val(val: object) -> str:
    if isinstance(val, list):
        return f"({','.join(_fmt_f32(x) for x in val)})"
    return str(val)


def _format_track(tr: dict[str, object]) -> str:
    tpath = str(tr.get("path", "?"))
    ttype_raw = tr.get("type", 0)
    ttype = _ANIM_TRACK_TYPE_NAMES.get(int(ttype_raw), str(ttype_raw)) if isinstance(ttype_raw, int) else str(ttype_raw)
    times = tr.get("times", [])
    vals = tr.get("vals", [])
    ts = ",".join(_fmt_f32(t) for t in times) if isinstance(times, list) else ""
    vs = ",".join(_format_anim_val(v) for v in vals) if isinstance(vals, list) else ""
    return f"{tpath}(type={ttype},times=[{ts}],vals=[{vs}])"


def _evaluate_anim_target(
    aps: dict[str, dict[str, dict[str, object]]], anim_name: str | None
) -> tuple[str | None, bool, bool]:
    """Return (summary, exact_len_2, exact_key_1_5_distinct_val) for AnimRoot/AnimPlayer/<anim_name>."""
    amap = aps.get("AnimRoot/AnimPlayer")
    if not isinstance(amap, dict) or not amap:
        return None, False, False
    tname = anim_name
    if not tname or tname not in amap:
        cands = _anim_non_reset_names(amap)
        if not cands:
            return None, False, False
        if anim_name:
            return f"MISSING({anim_name})", False, False
        tname = cands[0]
    meta = amap.get(tname)
    if not isinstance(meta, dict):
        return f"MISSING({tname})", False, False
    lv = meta.get("len")
    len_is_2 = isinstance(lv, (int, float)) and _to_f32(float(lv)) == _to_f32(2.0)
    tracks = meta.get("tracks", [])
    tr_strs: list[str] = []
    key_1_5_ok = False
    if isinstance(tracks, list):
        for tr in tracks:
            if not isinstance(tr, dict):
                continue
            tr_strs.append(_format_track(tr))
            tpath = str(tr.get("path", ""))
            ttype = tr.get("type")
            times = tr.get("times", [])
            vals = tr.get("vals", [])
            if (
                tpath == "Mover:position"
                and ttype in (0, "value")
                and isinstance(times, list)
                and isinstance(vals, list)
                and len(times) == 3
                and len(vals) == 3
                and all(isinstance(t, (int, float)) for t in times)
                and [_to_f32(float(t)) for t in times] == [_to_f32(0.0), _to_f32(1.0), _to_f32(1.5)]
            ):
                v0 = _format_anim_val(vals[0])
                v1 = _format_anim_val(vals[1])
                v2 = _format_anim_val(vals[2])
                if v2 != v0 and v2 != v1:
                    key_1_5_ok = True
    summary = f"AnimRoot/AnimPlayer/{tname}: len={_fmt_f32(lv)}, tracks=[{'; '.join(tr_strs)}]"
    return summary, len_is_2, key_1_5_ok


def _format_anim_summary(aps: dict[str, dict[str, dict[str, object]]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for ap_path, amap in sorted(aps.items()):
        sub_d: dict[str, str] = {}
        for aname, meta in sorted(amap.items()):
            lv = meta.get("len")
            ls = _fmt_f32(lv) if isinstance(lv, (int, float)) else str(lv)
            tracks = meta.get("tracks")
            if isinstance(tracks, list) and tracks:
                tlist = "; ".join(_format_track(tr) for tr in tracks if isinstance(tr, dict))
                sub_d[aname] = f"len={ls}, tracks=[{tlist}]"
            else:
                sub_d[aname] = f"len={ls}"
        out[ap_path] = sub_d
    return out


def _extract_shader_albedos(shader_txt: str) -> list[str]:
    stripped = _SHADER_COMMENT_RE.sub("", shader_txt)
    return [m.group(1).strip() for m in _ALBEDO_RE.finditer(stripped)]


def _extract_gd_consts(gd_txt: str) -> list[str]:
    return [f"{m.group(1)}={m.group(2).strip()}" for m in _GD_CONST_RE.finditer(gd_txt)]


def _analyze_side(
    root: Path, rel: str, raw: bytes, txt: str, params: dict[str, str], target_bytes: bytes | None
) -> dict[str, object]:
    info: dict[str, object] = {
        "raw_sha256": hashlib.sha256(raw).hexdigest()[:16],
        "byte_len": len(raw),
    }
    seed_raw, seed_err = _read_bytes_safe(SEED_ROOT, rel)
    if seed_err is None and seed_raw is not None:
        info["exact_to_seed"] = raw == seed_raw
    if target_bytes is not None:
        info["exact_to_target"] = raw == target_bytes

    is_tscn = rel.endswith(".tscn")
    is_proj = Path(rel).name == "project.godot"
    is_bus = rel.endswith("default_bus_layout.tres")
    is_shader = rel.endswith(".gdshader")
    is_gd = rel.endswith(".gd")

    if is_proj:
        stock = _stock_inspect_cua(root, rel, "project")
        _, _, _, norm, ov_fb = _parse_project_application_fallback(root, rel, txt)
        if stock is not None:
            # Never fall back to regex extraction when stock Godot ran and rejected the config.
            info["config_valid"] = bool(stock.get("config_valid", False)) and bool(stock.get("ok", False))
            info["override_cfg"] = bool(stock.get("override_cfg", False))
            if info["config_valid"]:
                info["project_name"] = stock.get("project_name")
                info["main_scene"] = stock.get("main_scene")
                info["main_scene_loadable"] = bool(stock.get("main_scene_loadable", False))
            else:
                info["project_name"] = "INVALID_CONFIG"
                info["main_scene"] = "INVALID_CONFIG"
                info["main_scene_loadable"] = False
        else:
            app_name, ms, loadable, _, _ = _parse_project_application_fallback(root, rel, txt)
            info["config_valid"] = True
            info["override_cfg"] = ov_fb
            info["project_name"] = app_name
            info["main_scene"] = ms
            info["main_scene_loadable"] = loadable
        info["proj_norm"] = norm

    if is_tscn:
        stock = _stock_inspect_cua(root, rel, "tscn")
        if stock is not None:
            info["scene_loadable"] = bool(stock.get("ok", False))
            if stock.get("ok"):
                nodes_raw = [nd for nd in stock.get("nodes", []) if isinstance(nd, dict)]
                all_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw)
                key_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw if _is_key_node_dict(nd))
                tgt_s = _select_target_nodes(rel, nodes_raw, params)
                info["nodes"] = all_s
                info["key_nodes"] = key_s
                if tgt_s:
                    info["target_nodes"] = tgt_s
                anims = stock.get("anims", {})
                if isinstance(anims, dict) and anims:
                    info["anim_players"] = anims
            else:
                info["nodes"] = "SCENE_LOAD_FAILED"
                info["key_nodes"] = "SCENE_LOAD_FAILED"
                info["target_nodes"] = "SCENE_LOAD_FAILED"
        else:
            all_s, key_s, tgt_s = _summarize_nodes_fallback(txt, rel=rel, params=params)
            info["nodes"] = all_s
            info["key_nodes"] = key_s
            if tgt_s:
                info["target_nodes"] = tgt_s
            has_ap, aps = _extract_named_animations_fallback(txt)
            if has_ap:
                info["anim_players"] = aps

    if is_bus:
        stock = _stock_inspect_cua(root, rel, "bus")
        if stock is not None:
            info["bus_layout_valid"] = bool(stock.get("ok", False))
            info["bus_layout"] = str(stock.get("bus_layout", "PROBE_ERROR")) if stock.get("ok") else str(
                stock.get("bus_layout", f"PROBE_ERROR({stock.get('probe_error', 'failed')})")
            )
        else:
            bl = _summarize_bus_layout_fallback(txt)
            info["bus_layout_valid"] = bool(bl) and not bl.startswith("INVALID")
            info["bus_layout"] = bl

    if is_shader:
        info["shader_albedo"] = _extract_shader_albedos(txt)
    if is_gd:
        info["gd_consts"] = _extract_gd_consts(txt)
        info["script_base"] = _extract_gd_base(txt)
        chk = _stock_check_gdscript(root, rel)
        if chk is not None:
            info["script_syntax_ok"] = chk
    return info


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    rel = sys.argv[1]
    params = _load_params()
    target_bytes = _expected_target_bytes(rel, params)

    sub_raw, sub_err = _read_bytes_safe(SUB_ROOT, rel)
    ref_raw, ref_err = _read_bytes_safe(REF_ROOT, rel)
    sub_txt: str | None = None
    ref_txt: str | None = None
    if sub_err is None and sub_raw is not None:
        if b"\x00" in sub_raw:
            sub_err = "binary file not supported by text inspector"
        else:
            try:
                sub_txt = sub_raw.decode("utf-8")
            except UnicodeDecodeError:
                sub_err = "non-UTF-8 binary file not supported by text inspector"
    if ref_err is None and ref_raw is not None:
        if b"\x00" in ref_raw:
            ref_err = "binary file not supported by text inspector"
        else:
            try:
                ref_txt = ref_raw.decode("utf-8")
            except UnicodeDecodeError:
                ref_err = "non-UTF-8 binary file not supported by text inspector"

    print(f"FILE: {rel}")
    if ref_err is not None:
        print(f"REF_ERROR: {ref_err}")
    if sub_err is not None:
        print(f"SUB_ERROR: {sub_err}")

    ref_info = (
        _analyze_side(REF_ROOT, rel, ref_raw, ref_txt, params, target_bytes)
        if (ref_raw is not None and ref_txt is not None)
        else {}
    )
    sub_info = (
        _analyze_side(SUB_ROOT, rel, sub_raw, sub_txt, params, target_bytes)
        if (sub_raw is not None and sub_txt is not None)
        else {}
    )

    is_tscn = rel.endswith((".tscn", ".tres"))
    is_strict = rel.endswith((".gd", ".gdshader"))
    is_proj = Path(rel).name == "project.godot"

    # Compact verdicts FIRST so they are never clipped by downstream judge output caps
    if ref_err is not None or sub_err is not None:
        print("MATCH: MISSING_OR_UNREADABLE")
    elif sub_txt is not None and ref_txt is not None and sub_raw is not None and ref_raw is not None:
        ref_cmp = str(ref_info["proj_norm"]) if is_proj and "proj_norm" in ref_info else ref_txt
        sub_cmp = str(sub_info["proj_norm"]) if is_proj and "proj_norm" in sub_info else sub_txt
        ref_empty = not ref_txt.strip()
        sub_empty = not sub_txt.strip()
        if ref_empty and sub_empty:
            print("MATCH: BOTH_EMPTY")
        elif ref_empty or sub_empty:
            print(f"MATCH: DIFFERENT (ref_empty={ref_empty}, sub_empty={sub_empty})")
        elif is_strict:
            print(f"MATCH: {'SAME' if ref_raw == sub_raw else 'DIFFERENT'}")
        else:
            same = compare_text(
                ref_cmp,
                sub_cmp,
                rel_tol=0.0 if is_tscn else 1e-5,
                abs_tol=0.0 if is_tscn else 1e-9,
                tscn=is_tscn,
                strict_bytes=False,
            )
            print(f"MATCH: {'SAME' if same else 'DIFFERENT'}")

    if "raw_sha256" in ref_info:
        print(f"RAW_SHA256_REF: {ref_info['raw_sha256']}")
    if "raw_sha256" in sub_info:
        print(f"RAW_SHA256_SUB: {sub_info['raw_sha256']}")

    if "exact_to_seed" in ref_info:
        print(f"EXACT_TO_SEED_REF: {ref_info['exact_to_seed']}")
    if "exact_to_seed" in sub_info:
        print(f"EXACT_TO_SEED_SUB: {sub_info['exact_to_seed']}")

    if "exact_to_target" in ref_info:
        print(f"EXACT_TO_TARGET_REF: {ref_info['exact_to_target']}")
    if "exact_to_target" in sub_info:
        print(f"EXACT_TO_TARGET_SUB: {sub_info['exact_to_target']}")

    if is_proj:
        if "config_valid" in ref_info:
            print(f"PROJECT_CONFIG_VALID_REF: {ref_info['config_valid']}")
            print(f"OVERRIDE_CFG_REF: {ref_info['override_cfg']}")
            print(f"PROJECT_NAME_REF: {ref_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_REF: {ref_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_REF: {ref_info['main_scene_loadable']}")
        if "config_valid" in sub_info:
            print(f"PROJECT_CONFIG_VALID_SUB: {sub_info['config_valid']}")
            print(f"OVERRIDE_CFG_SUB: {sub_info['override_cfg']}")
            print(f"PROJECT_NAME_SUB: {sub_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_SUB: {sub_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_SUB: {sub_info['main_scene_loadable']}")

    if "scene_loadable" in ref_info:
        print(f"SCENE_LOADABLE_REF: {ref_info['scene_loadable']}")
    if "scene_loadable" in sub_info:
        print(f"SCENE_LOADABLE_SUB: {sub_info['scene_loadable']}")

    # Strictly bounded target-node summary BEFORE variable-length lists so judge cap never hides targets
    if "target_nodes" in ref_info:
        print(f"TARGET_NODES_REF: {ref_info['target_nodes']}")
    if "target_nodes" in sub_info:
        print(f"TARGET_NODES_SUB: {sub_info['target_nodes']}")

    if "anim_players" in ref_info or "anim_players" in sub_info:
        raps = ref_info.get("anim_players", {})
        saps = sub_info.get("anim_players", {})
        assert isinstance(raps, dict) and isinstance(saps, dict)
        anim_name = params.get("anim_name")
        if "anim_players" in ref_info:
            rs, rlen2, rk15 = _evaluate_anim_target(raps, anim_name)
            if rs is not None:
                print(f"ANIM_TARGET_REF: {rs}")
                print(f"ANIM_TARGET_LEN_EXACT_2_REF: {rlen2}")
                print(f"ANIM_TARGET_KEY_1_5_REF: {rk15}")
            print(f"ANIM_MAP_REF: {_format_anim_summary(raps)}")
        if "anim_players" in sub_info:
            ss, slen2, sk15 = _evaluate_anim_target(saps, anim_name)
            if ss is not None:
                print(f"ANIM_TARGET_SUB: {ss}")
                print(f"ANIM_TARGET_LEN_EXACT_2_SUB: {slen2}")
                print(f"ANIM_TARGET_KEY_1_5_SUB: {sk15}")
            print(f"ANIM_MAP_SUB: {_format_anim_summary(saps)}")
        if "anim_players" in ref_info and "anim_players" in sub_info:
            print(f"ANIM_LENGTH_EXACT_MATCH: {_anim_players_equal(raps, saps)}")

    if "bus_layout" in ref_info or "bus_layout" in sub_info:
        if "bus_layout" in ref_info:
            print(f"BUS_LAYOUT_VALID_REF: {ref_info.get('bus_layout_valid', False)}")
            print(f"BUS_LAYOUT_REF: {ref_info['bus_layout']}")
        if "bus_layout" in sub_info:
            print(f"BUS_LAYOUT_VALID_SUB: {sub_info.get('bus_layout_valid', False)}")
            print(f"BUS_LAYOUT_SUB: {sub_info['bus_layout']}")
        if "bus_layout" in ref_info and "bus_layout" in sub_info:
            rbl = str(ref_info["bus_layout"])
            sbl = str(sub_info["bus_layout"])
            bl_ok = (
                bool(ref_info.get("bus_layout_valid"))
                and bool(sub_info.get("bus_layout_valid"))
                and bool(rbl)
                and not rbl.startswith(("INVALID", "PROBE_ERROR"))
                and rbl == sbl
            )
            print(f"BUS_LAYOUT_MATCH: {bl_ok}")

    if "shader_albedo" in ref_info:
        print(f"SHADER_ALBEDO_REF: {ref_info['shader_albedo']}")
    if "shader_albedo" in sub_info:
        print(f"SHADER_ALBEDO_SUB: {sub_info['shader_albedo']}")

    if "script_syntax_ok" in ref_info:
        print(f"SCRIPT_SYNTAX_OK_REF: {ref_info['script_syntax_ok']}")
    if "script_syntax_ok" in sub_info:
        print(f"SCRIPT_SYNTAX_OK_SUB: {sub_info['script_syntax_ok']}")
    if "script_base" in ref_info:
        print(f"SCRIPT_BASE_REF: {ref_info['script_base']}")
    if "script_base" in sub_info:
        print(f"SCRIPT_BASE_SUB: {sub_info['script_base']}")
    if "gd_consts" in ref_info:
        print(f"GD_CONSTS_REF: {ref_info['gd_consts']}")
    if "gd_consts" in sub_info:
        print(f"GD_CONSTS_SUB: {sub_info['gd_consts']}")

    # Variable-length node lists AFTER bounded target verdicts
    if "key_nodes" in ref_info and ref_info["key_nodes"] != ref_info.get("nodes"):
        print(f"KEY_NODES_REF: {ref_info['key_nodes']}")
    if "key_nodes" in sub_info and sub_info["key_nodes"] != sub_info.get("nodes"):
        print(f"KEY_NODES_SUB: {sub_info['key_nodes']}")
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
