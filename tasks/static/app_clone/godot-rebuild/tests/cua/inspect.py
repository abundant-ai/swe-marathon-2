#!/usr/bin/env python3
"""Safe project file inspection tool for CUA evidence (/cua/bin/inspect <rel_path>).

Reads a regular strictly valid UTF-8 text file (or validates a binary .pck export) inside
/cua/sub and /cua/ref without following symlinks. When stock Godot (/opt/gold/bin/godot) is
present, runs an isolated UID-10006 stockprobe inspection (private net+mount namespaces,
neutralized .gd stubs for scene loads, faithful non-executing --check-only for .gd syntax
validation, real-script signal signature validation, ConfigFile export_presets/.import
validation, and isolated --main-pack launch + scene inspection for .pck packs) to report
ground-truth Godot semantics. Never falls back to text heuristics when stock Godot rejects
a file; falls back to pure-Python helpers only when /opt/gold/bin/godot is absent (host unit tests).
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
import unicodedata
from decimal import Decimal, InvalidOperation
from pathlib import Path

_HERE_DIR = str(Path(__file__).resolve().parent)
sys.path = [p for p in sys.path if p != _HERE_DIR]
sys.path.insert(0, "/tests")
from verifier.compare import compare_text, normalize_tscn, validate_pck_file

SUB_ROOT = Path("/cua/sub")
REF_ROOT = Path("/cua/ref")
SEED_ROOT = Path("/cua/projects")
PARAMS_PATHS = (Path("/cua/priv/params.json"), Path("/logs/verifier/ux/params.json"), SEED_ROOT / "params.json")
GOLD_BIN = Path("/opt/gold/bin/godot")
MAX_BYTES = 128 * 1024
MAX_PCK_BYTES = 16 * 1024 * 1024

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
_BUS_BYPASS_KEY_RE = re.compile(r"^bus/(\d+)/bypass_fx$")
_BUS_EFF_KEY_RE = re.compile(r"^bus/(\d+)/effect/(\d+)/effect$")
_BUS_EN_KEY_RE = re.compile(r"^bus/(\d+)/effect/(\d+)/enabled$")
_SHADER_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/|//[^\n]*")
_ALBEDO_RE = re.compile(r"\bALBEDO\s*=\s*([^;\n]+);")
_GD_CONST_RE = re.compile(r"(?m)^\s*const\s+([A-Za-z_]\w*)(?:\s*:\s*[^=]+)?\s*:?=\s*([^\n#]+)")
_ESC_RE = re.compile(r'\\(u[0-9a-fA-F]{4}|U[0-9a-fA-F]{6}|[nrt"\\])')
_BUS_PARSE_ERR_RE = re.compile(
    r"(?:Parse Error|Error loading resource|Couldn't load file|Unexpected |Expected |ERROR: Failed loading resource)"
)
_PROJ_CFG_ERR_RE = re.compile(
    r"(?:config_version.*incompatible|(?:project\.godot|override\.cfg).*(?:Parse Error|Couldn't load|error code))"
)
_PCK_STDERR_ERR_RE = re.compile(r"(?:^|\n)\s*(?:ERROR:|SCRIPT ERROR:)")
_TSCN_EXT_ERR_RE = re.compile(
    r"(?:Parse Error:.*ext_resource|referenced non-existent resource|Failed loading resource|Couldn't load external resource)"
)
_GD_CLASS_NAME_RE = re.compile(r"\bclass_name\s+([^\W\d]\w*)")
_GD_BOX_HANDLER_RE = re.compile(r"(?m)^func\s+_on_box_mouse_entered\s*\(")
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
var _pending_saved_tree: Array = []
var _pending_conns: Array = []
var _pending_conn_objs: Array = []
var _pending_state_insts: Dictionary = {}
var _pending_state_scripts: Dictionary = {}
var _pending_auto_ap: AnimationPlayer = null
var _pending_auto_mover: CanvasItem = null
var _pending_auto_anim: String = ""
var _pending_auto_res: Dictionary = {}
var _pending_auto_pts: Dictionary = {}
var _pending_auto_max_err: float = 0.0
var _pending_auto_ticks: int = 0
var _pending_render_mode: String = ""
var _pending_dup_path: String = ""
var _pending_render_stage: int = 0
var _pending_img_a: Image = null
var _pending_img_b: Image = null
var _pending_img_c: Image = null
var _pending_img_far_a: Image = null
var _pending_img_far_no_cube: Image = null
var _pending_img_flr_blk: Image = null
var _pending_ref_cube: MeshInstance3D = null
var _pending_flr_bg: MeshInstance3D = null
var _pending_ref_lbl: Label = null
var _pending_saved_cam_xf: Transform3D = Transform3D()
var _pending_saved_cam: Camera3D = null
var _pending_pre_entry_xform: Dictionary = {}
var _pending_render_res: Dictionary = {}
var _pending_saved_layers: int = 1
var _pending_saved_vc: int = -1
var _pending_saved_vr: float = 1.0
var _pending_auto_is_phys: bool = false
var _pending_auto_hz: float = 60.0
var _pending_auto_done: bool = false
var _pending_auto_wait: int = 0
var _pending_auto_step: int = 0
var _frames: int = 0
var _done: bool = false

func _remap_list_active(val) -> bool:
	if not (val is PackedStringArray or val is Array):
		return false
	if val.size() == 0:
		return false
	var cur_loc = TranslationServer.get_locale()
	if cur_loc == "":
		cur_loc = "en"
	for entry_v in val:
		var entry = str(entry_v)
		var idx = entry.rfind(":")
		if idx <= 0:
			continue
		var tgt = entry.substr(0, idx)
		var loc = entry.substr(idx + 1)
		if tgt == "" or loc == "":
			continue
		if TranslationServer.compare_locales(cur_loc, loc) > 0 and FileAccess.file_exists(tgt):
			return true
	return false

func _has_translation_remap(rp: String) -> bool:
	var trem = ProjectSettings.get_setting_with_override("internationalization/locale/translation_remaps")
	if not (trem is Dictionary):
		return false
	var norm_rp = rp.simplify_path()
	if trem.has(norm_rp) and _remap_list_active(trem[norm_rp]):
		return true
	if norm_rp != rp and trem.has(rp) and _remap_list_active(trem[rp]):
		return true
	return false

func _register_uids_in_dir(dir_path: String, is_root: bool = true) -> void:
	var da = DirAccess.open(dir_path)
	if da == null:
		return
	if FileAccess.file_exists(dir_path.path_join(".gdignore")):
		return
	if (not is_root) and FileAccess.file_exists(dir_path.path_join("project.godot")):
		return
	da.list_dir_begin()
	var fn = da.get_next()
	while fn != "":
		if fn == "." or fn == ".." or fn == ".godot":
			fn = da.get_next()
			continue
		var full = dir_path.path_join(fn)
		if da.current_is_dir():
			_register_uids_in_dir(full, false)
		elif fn.ends_with(".uid"):
			var target = full.trim_suffix(".uid")
			if FileAccess.file_exists(target):
				var fa = FileAccess.open(full, FileAccess.READ)
				if fa != null:
					var u = fa.get_as_text().strip_edges()
					fa.close()
					if u.begins_with("uid://"):
						var uid_id = ResourceUID.text_to_id(u)
						if uid_id != ResourceUID.INVALID_ID:
							if not ResourceUID.has_id(uid_id):
								ResourceUID.add_id(uid_id, target)
							elif not FileAccess.file_exists(ResourceUID.get_id_path(uid_id)):
								ResourceUID.set_id(uid_id, target)
		elif fn.ends_with(".tscn") or fn.ends_with(".tres"):
			var fa2 = FileAccess.open(full, FileAccess.READ)
			if fa2 != null:
				var first_ln = fa2.get_line()
				fa2.close()
				var u_pos = first_ln.find('uid="uid://')
				if u_pos != -1:
					var rest = first_ln.substr(u_pos + 5)
					var q_end = rest.find('"')
					if q_end > 6:
						var u2 = rest.substr(0, q_end)
						var uid_id2 = ResourceUID.text_to_id(u2)
						if uid_id2 != ResourceUID.INVALID_ID:
							if not ResourceUID.has_id(uid_id2):
								ResourceUID.add_id(uid_id2, full)
							elif not FileAccess.file_exists(ResourceUID.get_id_path(uid_id2)):
								ResourceUID.set_id(uid_id2, full)
		fn = da.get_next()
	da.list_dir_end()

func _eff_canvas_material(ci: CanvasItem) -> Material:
	var cur: Node = ci
	while cur is CanvasItem:
		if cur.material != null:
			return cur.material
		if not cur.use_parent_material:
			break
		cur = cur.get_parent()
	return null

func _resolve_res_path(raw_p: String) -> String:
	if raw_p == "":
		return ""
	if raw_p.begins_with("uid://"):
		var uid_id = ResourceUID.text_to_id(raw_p)
		if uid_id != ResourceUID.INVALID_ID and ResourceUID.has_id(uid_id):
			return ResourceUID.get_id_path(uid_id).simplify_path()
		return raw_p
	var s = raw_p
	if not s.begins_with("res://") and not s.begins_with("user://") and not s.begins_with("/"):
		s = "res://" + s
	return s.simplify_path()

func _collect_state_conns(st: SceneState, out_conns: Array, out_objs: Array, visited: Dictionary = {}) -> void:
	if st == null:
		return
	var sid = st.get_instance_id()
	if visited.has(sid):
		return
	visited[sid] = true
	if st.get_node_count() > 0:
		var base_ps = st.get_node_instance(0)
		if base_ps is PackedScene:
			_collect_state_conns(base_ps.get_state(), out_conns, out_objs, visited)
	for ci in range(st.get_connection_count()):
		var src_p = str(st.get_connection_source(ci))
		var sig_n = str(st.get_connection_signal(ci))
		var tgt_p = str(st.get_connection_target(ci))
		var met_n = str(st.get_connection_method(ci))
		var binds = st.get_connection_binds(ci)
		var unbinds = st.get_connection_unbinds(ci)
		var cflags = st.get_connection_flags(ci)
		out_conns.append("%s.%s->%s:%s" % [src_p, sig_n, tgt_p, met_n])
		out_objs.append({
			"source": src_p,
			"signal": sig_n,
			"target": tgt_p,
			"method": met_n,
			"binds_count": binds.size(),
			"unbinds": unbinds,
			"flags": cflags,
		})

func _collect_state_instances(st: SceneState, out_map: Dictionary, visited: Dictionary = {}) -> void:
	if st == null:
		return
	var sid = st.get_instance_id()
	if visited.has(sid):
		return
	visited[sid] = true
	if st.get_node_count() > 0:
		var base_ps = st.get_node_instance(0)
		if base_ps is PackedScene:
			_collect_state_instances(base_ps.get_state(), out_map, visited)
	for ni in range(st.get_node_count()):
		var ips = st.get_node_instance(ni)
		if ips is PackedScene and ips.resource_path != "":
			var spath = str(st.get_node_path(ni)).trim_prefix("./")
			if spath != "" and spath != ".":
				out_map[spath] = ips.resource_path.simplify_path()

func _collect_state_scripts(st: SceneState, out_map: Dictionary, visited: Dictionary = {}) -> void:
	if st == null:
		return
	var sid = st.get_instance_id()
	if visited.has(sid):
		return
	visited[sid] = true
	if st.get_node_count() > 0:
		var base_ps = st.get_node_instance(0)
		if base_ps is PackedScene:
			_collect_state_scripts(base_ps.get_state(), out_map, visited)
	for ni in range(st.get_node_count()):
		var spath = str(st.get_node_path(ni)).trim_prefix("./")
		if spath == "":
			spath = "."
		for pi in range(st.get_node_property_count(ni)):
			if st.get_node_property_name(ni, pi) == &"script":
				var pval = st.get_node_property_value(ni, pi)
				if pval is Script:
					var srp = str(pval.resource_path)
					if srp != "" and not srp.contains("::"):
						out_map[spath] = srp.simplify_path()
					else:
						out_map[spath] = "EMBEDDED_SCRIPT"
				elif pval == null:
					out_map.erase(spath)

func _neutralize_state_scripts(st: SceneState, visited: Dictionary = {}) -> void:
	if st == null:
		return
	var sid = st.get_instance_id()
	if visited.has(sid):
		return
	visited[sid] = true
	for ni in range(st.get_node_count()):
		var ips = st.get_node_instance(ni)
		if ips is PackedScene:
			_neutralize_state_scripts(ips.get_state(), visited)
		for pi in range(st.get_node_property_count(ni)):
			var pv = st.get_node_property_value(ni, pi)
			if pv is GDScript:
				var bt: String = str(pv.get_instance_base_type())
				if bt == "":
					bt = "Node"
				pv.source_code = "extends " + bt + "\n"
				pv.reload()

func _disable_runtime_mutators(n: Node, keep_anim: bool = false) -> void:
	if (not keep_anim) and n is AnimationPlayer:
		n.autoplay = ""
		n.active = false
		n.stop()
	if n is Timer:
		n.autostart = false
		n.stop()
	if n is RemoteTransform3D or n is RemoteTransform2D:
		n.remote_path = NodePath("")
	for sig in n.get_signal_list():
		var sname = sig["name"]
		for c in n.get_signal_connection_list(sname):
			var cb: Callable = c["callable"]
			if n.is_connected(sname, cb):
				n.disconnect(sname, cb)
	for c in n.get_children():
		_disable_runtime_mutators(c, keep_anim)

func _count_diff_pixels(img_a: Image, img_b: Image) -> Dictionary:
	if img_a == null or img_b == null:
		return {"changed": 0, "green": 0, "w": 0, "h": 0, "cx": -1.0, "cy": -1.0}
	var w: int = mini(img_a.get_width(), img_b.get_width())
	var h: int = mini(img_a.get_height(), img_b.get_height())
	var changed: int = 0
	var green: int = 0
	var min_x: int = w
	var max_x: int = -1
	var min_y: int = h
	var max_y: int = -1
	for y in range(h):
		for x in range(w):
			var c1 = img_a.get_pixel(x, y)
			var c2 = img_b.get_pixel(x, y)
			var d = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), absf(c1.b - c2.b))
			if d > 0.05:
				changed += 1
				if x < min_x: min_x = x
				if x > max_x: max_x = x
				if y < min_y: min_y = y
				if y > max_y: max_y = y
				if c1.g > c1.r + 0.15 and c1.g > c1.b + 0.15 and c1.g > 0.25:
					green += 1
	var bw: int = (max_x - min_x + 1) if max_x >= min_x else 0
	var bh: int = (max_y - min_y + 1) if max_y >= min_y else 0
	var cx: float = 0.5 * float(min_x + max_x) if max_x >= min_x else -1.0
	var cy: float = 0.5 * float(min_y + max_y) if max_y >= min_y else -1.0
	return {"changed": changed, "green": green, "w": bw, "h": bh, "cx": cx, "cy": cy}

func _count_diff_in_rect(img_a: Image, img_b: Image, rect: Rect2) -> Dictionary:
	if img_a == null or img_b == null:
		return {"changed": 0, "outside": 0, "w": 0, "h": 0}
	var w: int = mini(img_a.get_width(), img_b.get_width())
	var h: int = mini(img_a.get_height(), img_b.get_height())
	var grown: Rect2 = rect.grow(2.0)
	var changed: int = 0
	var outside: int = 0
	var min_x: int = w
	var max_x: int = -1
	var min_y: int = h
	var max_y: int = -1
	for y in range(h):
		for x in range(w):
			var c1 = img_a.get_pixel(x, y)
			var c2 = img_b.get_pixel(x, y)
			var d = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), absf(c1.b - c2.b))
			if d > 0.05:
				if grown.has_point(Vector2(float(x), float(y))):
					changed += 1
					if x < min_x: min_x = x
					if x > max_x: max_x = x
					if y < min_y: min_y = y
					if y > max_y: max_y = y
				else:
					outside += 1
	var bw: int = (max_x - min_x + 1) if max_x >= min_x else 0
	var bh: int = (max_y - min_y + 1) if max_y >= min_y else 0
	return {"changed": changed, "outside": outside, "w": bw, "h": bh}

func _find_first_canvas_modulate(n: Node, target_canvas: RID) -> CanvasModulate:
	if n is CanvasModulate and n.is_visible_in_tree() and n.is_inside_tree() and n.get_canvas() == target_canvas:
		return n
	for ch in n.get_children():
		var hit = _find_first_canvas_modulate(ch, target_canvas)
		if hit != null:
			return hit
	return null

func _collect_canvas_modulate(n: Node, target_canvas: RID) -> Color:
	var gname = "_canvas_modulate_" + str(target_canvas.get_id())
	var grp = get_nodes_in_group(gname)
	for gnode in grp:
		if gnode is CanvasModulate and gnode.is_visible_in_tree() and gnode.is_inside_tree() and gnode.get_canvas() == target_canvas:
			return gnode.color
	var first_cm = _find_first_canvas_modulate(n, target_canvas)
	return first_cm.color if first_cm != null else Color(1, 1, 1, 1)

func _cube_interior_coverage(img_a: Image, img_rc: Image, img_c: Image) -> Dictionary:
	if img_a == null or img_rc == null or img_c == null:
		return {"interior": 0, "covered": 0}
	var w: int = mini(mini(img_a.get_width(), img_rc.get_width()), img_c.get_width())
	var h: int = mini(mini(img_a.get_height(), img_rc.get_height()), img_c.get_height())
	var ref_mask := PackedByteArray()
	ref_mask.resize(w * h)
	var min_x := w
	var max_x := -1
	var min_y := h
	var max_y := -1
	for y in range(h):
		var row_off = y * w
		for x in range(w):
			var cr = img_rc.get_pixel(x, y)
			var cb = img_c.get_pixel(x, y)
			if maxf(maxf(absf(cr.r - cb.r), absf(cr.g - cb.g)), absf(cr.b - cb.b)) > 0.05:
				ref_mask[row_off + x] = 1
				if x < min_x: min_x = x
				if x > max_x: max_x = x
				if y < min_y: min_y = y
				if y > max_y: max_y = y
	if max_x < min_x or max_y < min_y:
		return {"interior": 0, "covered": 0}
	var interior := 0
	var covered := 0
	for y in range(maxi(1, min_y), mini(h - 1, max_y + 1)):
		var row_off = y * w
		for x in range(maxi(1, min_x), mini(w - 1, max_x + 1)):
			var idx = row_off + x
			if (
				ref_mask[idx] == 1
				and ref_mask[idx - 1] == 1
				and ref_mask[idx + 1] == 1
				and ref_mask[idx - w] == 1
				and ref_mask[idx + w] == 1
			):
				interior += 1
				var ca = img_a.get_pixel(x, y)
				var cb2 = img_c.get_pixel(x, y)
				if maxf(maxf(absf(ca.r - cb2.r), absf(ca.g - cb2.g)), absf(ca.b - cb2.b)) > 0.03:
					covered += 1
	return {"interior": interior, "covered": covered}

func _floor_opacity_bleed(img_a: Image, img_no_flr: Image, img_no_cube: Image, img_blk: Image, img_wht: Image) -> float:
	if img_a == null or img_no_flr == null or img_no_cube == null or img_blk == null or img_wht == null:
		return 1.0
	var w: int = mini(mini(img_a.get_width(), img_no_flr.get_width()), mini(img_blk.get_width(), img_wht.get_width()))
	var h: int = mini(mini(img_a.get_height(), img_no_flr.get_height()), mini(img_blk.get_height(), img_wht.get_height()))
	var max_bleed := 0.0
	var samples := 0
	for y in range(2, h - 2, 4):
		for x in range(2, w - 2, 4):
			var ca = img_a.get_pixel(x, y)
			var cnf = img_no_flr.get_pixel(x, y)
			var df = maxf(maxf(absf(ca.r - cnf.r), absf(ca.g - cnf.g)), absf(ca.b - cnf.b))
			if df <= 0.08:
				continue
			var cnc = img_no_cube.get_pixel(x, y)
			var dc = maxf(maxf(absf(ca.r - cnc.r), absf(ca.g - cnc.g)), absf(ca.b - cnc.b))
			if dc > 0.03:
				continue
			var cb = img_blk.get_pixel(x, y)
			var cw = img_wht.get_pixel(x, y)
			var bl = maxf(maxf(absf(cw.r - cb.r), absf(cw.g - cb.g)), absf(cw.b - cb.b))
			samples += 1
			if bl > max_bleed:
				max_bleed = bl
	return max_bleed if samples >= 50 else 1.0

func _mask_iou(img_actual: Image, img_ref: Image, img_bg: Image, rect: Rect2) -> float:
	if img_actual == null or img_ref == null or img_bg == null:
		return 0.0
	var w: int = mini(mini(img_actual.get_width(), img_ref.get_width()), img_bg.get_width())
	var h: int = mini(mini(img_actual.get_height(), img_ref.get_height()), img_bg.get_height())
	var x0: int = clampi(int(floor(rect.position.x)) - 4, 0, w)
	var x1: int = clampi(int(ceil(rect.end.x)) + 4, 0, w)
	var y0: int = clampi(int(floor(rect.position.y)) - 4, 0, h)
	var y1: int = clampi(int(ceil(rect.end.y)) + 4, 0, h)
	var inter := 0
	var uni := 0
	for y in range(y0, y1):
		for x in range(x0, x1):
			var bg = img_bg.get_pixel(x, y)
			var ca = img_actual.get_pixel(x, y)
			var cr = img_ref.get_pixel(x, y)
			var ma = maxf(maxf(absf(ca.r - bg.r), absf(ca.g - bg.g)), absf(ca.b - bg.b)) > 0.05
			var mr = maxf(maxf(absf(cr.r - bg.r), absf(cr.g - bg.g)), absf(cr.b - bg.b)) > 0.05
			if ma or mr:
				uni += 1
				if ma and mr:
					inter += 1
	return (float(inter) / float(uni)) if uni > 0 else 0.0

func _eff_canvas_modulate(ci: CanvasItem, root_n: Node = null) -> Color:
	var c: Color = ci.self_modulate * ci.modulate
	if not ci.top_level:
		var cur: Node = ci.get_parent()
		while cur != null:
			if cur is CanvasItem:
				c = c * cur.modulate
				if cur.top_level:
					break
			cur = cur.get_parent()
	if root_n != null and ci.is_inside_tree():
		c = c * _collect_canvas_modulate(root_n, ci.get_canvas())
	return c

func _eff_canvas_alpha(ci: CanvasItem) -> float:
	return _eff_canvas_modulate(ci).a

func _is_clipped_by_ancestor(ctrl: Control) -> bool:
	var rect := ctrl.get_global_rect()
	var cur: Node = ctrl.get_parent()
	while cur != null:
		if cur is Control and cur.clip_contents:
			var arect: Rect2 = cur.get_global_rect()
			if not arect.encloses(rect):
				return true
		if cur is CanvasItem and cur.top_level:
			break
		cur = cur.get_parent()
	return false

func _font_glyph_ok(lbl: Label) -> bool:
	var fnt: Font = lbl.label_settings.font if (lbl.label_settings != null and lbl.label_settings.font != null) else lbl.get_theme_font("font")
	var fsz: int = lbl.label_settings.font_size if lbl.label_settings != null else lbl.get_theme_font_size("font_size")
	if fnt == null or fsz < 4:
		return false
	var cur_f: Font = fnt
	var depth := 0
	while cur_f is FontVariation and depth < 16:
		var fv: FontVariation = cur_f
		var vt: Transform2D = fv.variation_transform
		var lx: float = vt.x.length()
		var ly: float = vt.y.length()
		if (
			vt.determinant() <= 1e-3
			or vt.x.x < 0.5
			or vt.y.y < 0.5
			or lx < 0.5
			or ly < 0.5
			or absf(vt.x.y) > 0.15 * lx
			or absf(vt.y.x) > 0.15 * ly
			or maxf(lx / ly, ly / lx) > 2.0
			or absf(fv.variation_embolden) > 0.5
			or fv.spacing_glyph < -2
		):
			return false
		cur_f = fv.base_font
		depth += 1
	if lbl.text != "":
		if lbl.is_auto_translating() and lbl.atr(lbl.text) != lbl.text:
			return false
		var disp_txt = lbl.text.to_upper() if lbl.uppercase else lbl.text
		var ssz = fnt.get_string_size(disp_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, fsz)
		if ssz.x < 4.0 or ssz.y < 4.0:
			return false
	return true

func _control_offset_xf_state(ctrl: Control) -> String:
	var cur: Node = ctrl
	var any_enabled := false
	while cur != null:
		if cur is Control:
			var en_v = cur.get("offset_transform_enabled")
			if en_v is bool and en_v:
				any_enabled = true
				var op = cur.get("offset_transform_position")
				var opr = cur.get("offset_transform_position_ratio")
				var osc = cur.get("offset_transform_scale")
				var orot = cur.get("offset_transform_rotation")
				var op_v: Vector2 = op if op is Vector2 else Vector2.ZERO
				var opr_v: Vector2 = opr if opr is Vector2 else Vector2.ZERO
				var osc_v: Vector2 = osc if osc is Vector2 else Vector2.ONE
				var orot_v: float = float(orot) if (orot is float or orot is int) else 0.0
				if (
					op_v.distance_to(Vector2.ZERO) > 1e-4
					or opr_v.distance_to(Vector2.ZERO) > 1e-4
					or osc_v.distance_to(Vector2.ONE) > 1e-4
					or absf(orot_v) > 1e-4
				):
					return "active(pos=(%.2f,%.2f),pr=(%.2f,%.2f),sc=(%.2f,%.2f),rot=%.3f)" % [
						op_v.x, op_v.y, opr_v.x, opr_v.y, osc_v.x, osc_v.y, orot_v
					]
		if cur is CanvasItem and cur.top_level:
			break
		cur = cur.get_parent()
	return "identity" if any_enabled else "off"

func _walk_saved_paths(n: Node, root_n: Node, out: Array) -> void:
	var npath = "." if n == root_n else str(root_n.get_path_to(n))
	out.append({"name": str(n.name), "path": npath, "type": n.get_class()})
	for c in n.get_children():
		_walk_saved_paths(c, root_n, out)

func _walk_nodes(n: Node, root_n: Node, out: Array, anims: Dictionary) -> void:
	var par = "<root>" if n == root_n else (
		"." if n.get_parent() == root_n else str(root_n.get_path_to(n.get_parent()))
	)
	var npath = "." if n == root_n else str(root_n.get_path_to(n))
	var item := {
		"name": str(n.name),
		"path": npath,
		"type": n.get_class(),
		"parent": par,
	}
	if n != root_n and _pending_state_insts.has(npath):
		item["instance"] = _pending_state_insts[npath]
	var scr = n.get_script()
	if scr is Script:
		var srp = str(scr.resource_path)
		if srp != "" and not srp.contains("::"):
			item["script"] = srp
		else:
			item["script"] = "EMBEDDED_SCRIPT"
	elif _pending_state_scripts.has(npath):
		item["script"] = _pending_state_scripts[npath]
	if n is CanvasItem:
		item["vis"] = n.is_visible_in_tree()
		item["vlayer"] = n.visibility_layer
		item["clipc"] = int(n.clip_children)
		item["has_mat"] = (_eff_canvas_material(n) != null)
		var emod = _eff_canvas_modulate(n, root_n)
		var ea = emod.a
		if n is ColorRect:
			item["color"] = [n.color.r, n.color.g, n.color.b, n.color.a]
			var ec = n.color * emod
			item["ecol"] = [ec.r, ec.g, ec.b, ec.a]
			item["eff_alpha"] = ec.a
		elif n is Label:
			var fa: float = n.get_theme_color("font_color").a
			if n.label_settings != null:
				fa = n.label_settings.font_color.a
			item["font_alpha"] = fa
			item["eff_alpha"] = ea * fa
		else:
			item["eff_alpha"] = ea
	elif n is Node3D:
		item["vis"] = n.is_visible_in_tree()
	if n is Label:
		item["text"] = n.text
		var vc_val = int(_pending_render_res["dup_orig_vc"]) if (_pending_render_res.has("dup_orig_vc") and npath == _pending_dup_path) else n.visible_characters
		var vr_val = float(_pending_render_res["dup_orig_vr"]) if (_pending_render_res.has("dup_orig_vr") and npath == _pending_dup_path) else n.visible_ratio
		item["vchars"] = vc_val
		item["vratio"] = vr_val
		item["lskip"] = n.lines_skipped
		item["vlines"] = n.get_visible_line_count()
		item["lclip"] = n.clip_text or (int(n.text_overrun_behavior) != 0)
		var lsb = n.get_theme_stylebox("normal")
		var lpad_x = (lsb.get_margin(SIDE_LEFT) + lsb.get_margin(SIDE_RIGHT)) if lsb != null else 0.0
		var lpad_y = (lsb.get_margin(SIDE_TOP) + lsb.get_margin(SIDE_BOTTOM)) if lsb != null else 0.0
		item["lpad"] = [lpad_x, lpad_y]
		var g_ok = _font_glyph_ok(n)
		if _pending_render_res.has("dup_px") and npath == _pending_dup_path:
			var d_px = int(_pending_render_res["dup_px"])
			var d_w = int(_pending_render_res.get("dup_w", 0))
			var d_h = int(_pending_render_res.get("dup_h", 0))
			var d_out = int(_pending_render_res.get("dup_out", 0))
			var r_px = int(_pending_render_res.get("ref_dup_px", 0))
			var r_w = int(_pending_render_res.get("ref_dup_w", 0))
			var r_h = int(_pending_render_res.get("ref_dup_h", 0))
			var d_iou = float(_pending_render_res.get("dup_iou", 1.0))
			var ref_match = true
			if r_px >= 40:
				ref_match = (
					float(d_px) >= 0.80 * float(r_px)
					and float(d_w) >= 0.85 * float(r_w)
					and float(d_w) <= 1.15 * float(r_w)
					and float(d_h) >= 0.75 * float(r_h)
					and float(d_h) <= 1.25 * float(r_h)
					and d_iou >= 0.70
				)
			g_ok = g_ok and (d_out == 0) and (d_px >= 120) and (d_w >= 40) and (d_h >= 8) and ref_match
		item["glyph_ok"] = g_ok
	if n is MeshInstance3D:
		item["layers"] = n.layers
		item["cast"] = int(n.cast_shadow)
		item["gtrans"] = n.transparency
		item["caabb_empty"] = (n.custom_aabb == AABB())
		if n.custom_aabb != AABB():
			var ca: AABB = n.custom_aabb
			item["caabb"] = [ca.position.x, ca.position.y, ca.position.z, ca.size.x, ca.size.y, ca.size.z]
		item["has_mesh"] = (n.mesh != null)
		item["vr"] = [n.visibility_range_begin, n.visibility_range_end]
		if n.mesh is PlaneMesh:
			item["psize"] = [n.mesh.size.x, n.mesh.size.y]
			item["pflip"] = n.mesh.flip_faces
			var coff: Vector3 = n.mesh.center_offset
			item["pcoff"] = [coff.x, coff.y, coff.z]
			var mab: AABB = n.mesh.get_aabb()
			item["maabb"] = [mab.position.x, mab.position.y, mab.position.z, mab.size.x, mab.size.y, mab.size.z]
		elif n.mesh is BoxMesh:
			item["bsize"] = [n.mesh.size.x, n.mesh.size.y, n.mesh.size.z]
		var smat = null
		if n.mesh != null and n.mesh.get_surface_count() > 0:
			smat = n.get_active_material(0)
		var has_overlay = (n.material_overlay != null)
		var has_next = (smat != null and smat.next_pass != null)
		var has_grow = false
		var has_fixed = false
		var has_dfade = false
		var has_pfade = false
		var bmode := 0
		if smat is BaseMaterial3D:
			item["cull"] = int(smat.cull_mode)
			item["mtrans"] = int(smat.transparency)
			item["malpha"] = smat.albedo_color.a
			has_grow = smat.grow and absf(smat.grow_amount) > 1e-4
			has_fixed = smat.fixed_size
			has_dfade = (int(smat.distance_fade_mode) != 0)
			has_pfade = smat.proximity_fade_enabled
			bmode = int(smat.billboard_mode)
		var sh_code_ok := false
		if smat is ShaderMaterial and smat.shader != null and smat.shader.resource_path != "":
			var sh_rp = smat.shader.resource_path.simplify_path()
			item["shader"] = sh_rp
			var has_sh_remap = FileAccess.file_exists(sh_rp + ".remap")
			var has_sh_trem = _has_translation_remap(sh_rp)
			var phys_sh = FileAccess.get_file_as_string(sh_rp) if FileAccess.file_exists(sh_rp) else ""
			sh_code_ok = (not has_sh_remap) and (not has_sh_trem) and (phys_sh != "") and (smat.shader.code == phys_sh)
		else:
			item["shader"] = "NONE"
		var pre_xf_ok := true
		if _pending_pre_entry_xform.has(npath):
			var pxf_d: Dictionary = _pending_pre_entry_xform[npath]
			var pre_p: Vector3 = pxf_d["pos"]
			var pre_b: Basis = pxf_d["basis"]
			if pre_p.distance_to(n.position) > 1e-4 or not pre_b.is_equal_approx(n.basis):
				pre_xf_ok = false
		var smat_is_std = (smat is StandardMaterial3D)
		if _pending_render_res.has("floor_px") and npath == "Floor":
			var fpx = int(_pending_render_res["floor_px"])
			var vp_w = float(_pending_render_res.get("vp_w", 1152))
			var vp_h = float(_pending_render_res.get("vp_h", 648))
			var vp_area = maxf(1.0, vp_w * vp_h)
			var far_ok := true
			if _pending_render_res.has("floor_far_px"):
				far_ok = int(_pending_render_res["floor_far_px"]) >= int(maxf(4000.0, 0.012 * vp_area))
			var flr_op_ok := true
			if _pending_render_res.has("floor_bleed"):
				flr_op_ok = float(_pending_render_res["floor_bleed"]) <= 0.015
			var flr_std_ok = (
				(n.mesh is PlaneMesh)
				and smat_is_std
				and int(smat.shading_mode) == BaseMaterial3D.SHADING_MODE_PER_PIXEL
				and int(smat.cull_mode) != BaseMaterial3D.CULL_FRONT
				and int(smat.transparency) == BaseMaterial3D.TRANSPARENCY_DISABLED
				and smat.albedo_color.a >= 0.99
				and absf(smat.albedo_color.r - 0.28) <= 0.02
				and absf(smat.albedo_color.g - 0.52) <= 0.02
				and absf(smat.albedo_color.b - 0.72) <= 0.02
				and smat.albedo_texture == null
				and (not smat.emission_enabled)
				and (not smat.disable_receive_shadows)
				and (not smat.detail_enabled)
				and (not smat.vertex_color_use_as_albedo)
				and (not smat.rim_enabled)
				and (not smat.backlight_enabled)
				and (not smat.clearcoat_enabled)
				and (not smat.subsurf_scatter_enabled)
				and (not smat.refraction_enabled)
				and smat.metallic <= 0.05
				and smat.roughness >= 0.90
			)
			item["fdraw"] = (
				pre_xf_ok
				and flr_std_ok
				and (not has_overlay)
				and (not has_next)
				and (not has_grow)
				and (not has_fixed)
				and (not has_dfade)
				and (not has_pfade)
				and (bmode == 0)
				and far_ok
				and flr_op_ok
				and (fpx >= int(0.15 * vp_area) and fpx <= int(0.75 * vp_area))
				and (int(_pending_render_res.get("floor_h", 0)) >= int(0.25 * vp_h))
			)
		if _pending_render_res.has("cube_px") and npath == "Cube":
			var vp_w2 = float(_pending_render_res.get("vp_w", 1152))
			var vp_h2 = float(_pending_render_res.get("vp_h", 648))
			var vp_area2 = maxf(1.0, vp_w2 * vp_h2)
			var seed_rgb_ok := true
			var seed_rgb_env := OS.get_environment("CUA_SEED_CUBE_RGB")
			if seed_rgb_env != "" and smat_is_std:
				var rgb_parts := seed_rgb_env.split(",")
				if rgb_parts.size() == 3:
					var sr := float(rgb_parts[0])
					var sg := float(rgb_parts[1])
					var sb := float(rgb_parts[2])
					seed_rgb_ok = (
						absf(smat.albedo_color.r - sr) <= 0.02
						and absf(smat.albedo_color.g - sg) <= 0.02
						and absf(smat.albedo_color.b - sb) <= 0.02
					)
			var cube_std_ok = (
				(n.mesh is BoxMesh)
				and smat_is_std
				and int(smat.shading_mode) == BaseMaterial3D.SHADING_MODE_PER_PIXEL
				and int(smat.cull_mode) != BaseMaterial3D.CULL_FRONT
				and int(smat.transparency) == BaseMaterial3D.TRANSPARENCY_DISABLED
				and smat.albedo_color.a >= 0.99
				and seed_rgb_ok
				and smat.albedo_texture == null
				and (not smat.emission_enabled)
				and (not smat.disable_receive_shadows)
				and (not smat.detail_enabled)
				and (not smat.vertex_color_use_as_albedo)
				and (not smat.rim_enabled)
				and (not smat.backlight_enabled)
				and (not smat.clearcoat_enabled)
				and (not smat.subsurf_scatter_enabled)
				and (not smat.refraction_enabled)
				and smat.metallic <= 0.05
				and smat.roughness >= 0.90
			)
			var cube_pos_ok := true
			var cam3 = root_n.get_node_or_null("Camera3D")
			if cam3 is Camera3D:
				var proj_p: Vector2 = cam3.unproject_position(n.global_position)
				var ccx: float = float(_pending_render_res.get("cube_cx", -1.0))
				var ccy: float = float(_pending_render_res.get("cube_cy", -1.0))
				if ccx < 0.0 or absf(ccx - proj_p.x) > 25.0 or absf(ccy - proj_p.y) > 25.0:
					cube_pos_ok = false
			var cube_shape_ok := true
			if _pending_render_res.has("ref_cube_px") and int(_pending_render_res["ref_cube_px"]) >= 500:
				var c_px = float(_pending_render_res["cube_px"])
				var c_w = float(_pending_render_res.get("cube_w", 0))
				var c_h = float(_pending_render_res.get("cube_h", 0))
				var c_cx = float(_pending_render_res.get("cube_cx", -1.0))
				var c_cy = float(_pending_render_res.get("cube_cy", -1.0))
				var rc_px = float(_pending_render_res["ref_cube_px"])
				var rc_w = float(_pending_render_res.get("ref_cube_w", 0))
				var rc_h = float(_pending_render_res.get("ref_cube_h", 0))
				var rc_cx = float(_pending_render_res.get("ref_cube_cx", -1.0))
				var rc_cy = float(_pending_render_res.get("ref_cube_cy", -1.0))
				var ci_tot = int(_pending_render_res.get("cube_int_tot", 0))
				var ci_cov = int(_pending_render_res.get("cube_int_cov", 0))
				var int_ok = (ci_tot == 0) or (float(ci_cov) >= 0.98 * float(ci_tot))
				cube_shape_ok = (
					int_ok
					and c_px >= 0.80 * rc_px and c_px <= 1.20 * rc_px
					and c_w >= 0.85 * rc_w and c_w <= 1.15 * rc_w
					and c_h >= 0.85 * rc_h and c_h <= 1.15 * rc_h
					and absf(c_cx - rc_cx) <= 10.0
					and absf(c_cy - rc_cy) <= 10.0
				)
			var cube_far_ok := true
			if _pending_render_res.has("ref_cube_far_px") and int(_pending_render_res["ref_cube_far_px"]) >= 60:
				var cf_px = float(_pending_render_res.get("cube_far_px", 0))
				var rcf_px = float(_pending_render_res["ref_cube_far_px"])
				cube_far_ok = (cf_px >= 0.65 * rcf_px and cf_px <= 1.35 * rcf_px)
			var min_c_px = int(maxf(500.0, 0.005 * vp_area2))
			var min_c_dim = int(maxf(20.0, 0.05 * minf(vp_w2, vp_h2)))
			item["cdraw"] = (
				pre_xf_ok
				and cube_std_ok
				and (not has_overlay)
				and (not has_next)
				and (not has_grow)
				and (not has_fixed)
				and (not has_dfade)
				and (not has_pfade)
				and (bmode == 0)
				and cube_pos_ok
				and cube_shape_ok
				and cube_far_ok
				and (int(_pending_render_res["cube_px"]) >= min_c_px)
				and (int(_pending_render_res.get("cube_w", 0)) >= min_c_dim)
				and (int(_pending_render_res.get("cube_h", 0)) >= min_c_dim)
			)
		if _pending_render_res.has("shader_px") and npath == "ShaderBox":
			var spx = int(_pending_render_res["shader_px"])
			var gpx = int(_pending_render_res.get("shader_green_px", 0))
			var cam_mask_ok = bool(_pending_render_res.get("shader_cam_mask_ok", true))
			item["sdraw"] = sh_code_ok and cam_mask_ok and (not has_overlay) and (not has_next) and (gpx >= 1000) and (gpx * 2 >= spx)
	if n is Control:
		item["off"] = [n.offset_left, n.offset_top, n.offset_right, n.offset_bottom]
		item["pos"] = [n.position.x, n.position.y]
		item["gpos"] = [n.global_position.x, n.global_position.y]
		item["size"] = [n.size.x, n.size.y]
		var cmin_v = n.get("custom_minimum_size")
		if cmin_v is Vector2:
			item["cmin"] = [cmin_v.x, cmin_v.y]
		var cmax_v = n.get("custom_maximum_size")
		if cmax_v is Vector2:
			item["cmax"] = [cmax_v.x, cmax_v.y]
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
		item["cbasis"] = [xf.x.x, xf.x.y, xf.y.x, xf.y.y]
		item["otxf"] = _control_offset_xf_state(n)
		if _is_clipped_by_ancestor(n):
			item["clipped"] = true
		if n.top_level:
			item["top_level"] = true
	elif n is Node3D:
		var use_pos3: Vector3 = n.position
		var use_b3: Basis = n.basis
		if _pending_pre_entry_xform.has(npath):
			var pxf_n: Dictionary = _pending_pre_entry_xform[npath]
			var pp3: Vector3 = pxf_n["pos"]
			var pb3: Basis = pxf_n["basis"]
			if pp3.distance_to(use_pos3) > 1e-4 or not pb3.is_equal_approx(use_b3):
				use_pos3 = pp3
				use_b3 = pb3
		item["pos3"] = [use_pos3.x, use_pos3.y, use_pos3.z]
		item["scale3"] = [n.scale.x, n.scale.y, n.scale.z]
		item["rot3"] = [n.rotation.x, n.rotation.y, n.rotation.z]
		item["basis3"] = [
			use_b3.x.x, use_b3.x.y, use_b3.x.z,
			use_b3.y.x, use_b3.y.y, use_b3.y.z,
			use_b3.z.x, use_b3.z.y, use_b3.z.z,
		]
	if n is AnimationPlayer:
		var ap_path = str(root_n.name) if n == root_n else "%s/%s" % [str(root_n.name), str(root_n.get_path_to(n))]
		var amap := {}
		var rn: Node = n.get_node_or_null(n.root_node)
		var direct_mover: Node = root_n.get_node_or_null("Mover")
		var names = Array(n.get_animation_list())
		names.sort()
		for an in names:
			var a: Animation = n.get_animation(an)
			var tracks := []
			for ti in range(a.get_track_count()):
				var ttimes := []
				var tvals := []
				var vtypes := []
				var ttrans := []
				for ki in range(a.track_get_key_count(ti)):
					ttimes.append(a.track_get_key_time(ti, ki))
					ttrans.append(a.track_get_key_transition(ti, ki))
					var kv = a.track_get_key_value(ti, ki)
					if kv is Vector2:
						tvals.append([kv.x, kv.y])
						vtypes.append("Vector2")
					elif kv is Vector3:
						tvals.append([kv.x, kv.y, kv.z])
						vtypes.append("Vector3")
					else:
						tvals.append(str(kv))
						vtypes.append(type_string(typeof(kv)))
				var tp_str = str(a.track_get_path(ti))
				var node_part = tp_str.split(":")[0]
				var target_node = rn.get_node_or_null(node_part) if rn != null else null
				var resolves_direct_mover = (direct_mover != null and target_node == direct_mover)
				tracks.append({
					"path": tp_str,
					"type": a.track_get_type(ti),
					"interp": a.track_get_interpolation_type(ti),
					"update_mode": a.value_track_get_update_mode(ti) if a.track_get_type(ti) == Animation.TYPE_VALUE else -1,
					"transitions": ttrans,
					"enabled": a.track_is_enabled(ti),
					"resolves_direct_mover": resolves_direct_mover,
					"times": ttimes,
					"vals": tvals,
					"vtypes": vtypes,
				})
			var sampled := {}
			if direct_mover != null and n.active:
				var saved_pos: Vector2 = direct_mover.position
				n.assigned_animation = an
				n.seek(0.25, true)
				var s025: Vector2 = direct_mover.position
				n.seek(0.5, true)
				var s05: Vector2 = direct_mover.position
				n.seek(0.75, true)
				var s075: Vector2 = direct_mover.position
				n.seek(1.0, true)
				var s1: Vector2 = direct_mover.position
				n.seek(1.25, true)
				var s125: Vector2 = direct_mover.position
				n.seek(1.5, true)
				var s15: Vector2 = direct_mover.position
				# Also test live playback advancement from 0.0 across quarter-second intervals
				direct_mover.position = saved_pos
				n.stop()
				n.play(an)
				n.advance(0.25)
				var p025: Vector2 = direct_mover.position
				n.advance(0.25)
				var p05: Vector2 = direct_mover.position
				n.advance(0.25)
				var p075: Vector2 = direct_mover.position
				n.advance(0.25)
				var p1: Vector2 = direct_mover.position
				var cur10: float = n.current_animation_position
				n.advance(0.25)
				var p125: Vector2 = direct_mover.position
				n.advance(0.25)
				var p15: Vector2 = direct_mover.position
				var cur15: float = n.current_animation_position
				n.stop()
				direct_mover.position = saved_pos
				sampled = {
					"s025": [s025.x, s025.y],
					"s05": [s05.x, s05.y],
					"s075": [s075.x, s075.y],
					"s1": [s1.x, s1.y],
					"s125": [s125.x, s125.y],
					"s15": [s15.x, s15.y],
					"p025": [p025.x, p025.y],
					"p05": [p05.x, p05.y],
					"p075": [p075.x, p075.y],
					"p1": [p1.x, p1.y],
					"p125": [p125.x, p125.y],
					"p15": [p15.x, p15.y],
					"cur10": cur10,
					"cur15": cur15,
					"speed_scale": n.speed_scale,
					"cb_proc": int(n.callback_mode_process),
					"can_proc": n.can_process(),
				}
				if _pending_auto_res.has(str(an)):
					sampled["auto_cur"] = _pending_auto_res[str(an)]["cur"]
					sampled["auto_pos"] = _pending_auto_res[str(an)]["pos"]
					sampled["auto_pts"] = _pending_auto_res[str(an)]["pts"]
					sampled["auto_max_err"] = _pending_auto_res[str(an)]["max_err"]
					sampled["auto_ticks"] = _pending_auto_res[str(an)]["ticks"]
					sampled["auto_hz"] = _pending_auto_res[str(an)]["hz"]
					sampled["auto_reached_15"] = _pending_auto_res[str(an)]["reached_15"]
			amap[str(an)] = {
				"len": a.length,
				"len_exact_2": (a.length == 2.0),
				"ap_active": n.active,
				"sampled": sampled,
				"tracks": tracks,
			}
		anims[ap_path] = amap
	out.append(item)
	for c in n.get_children():
		_walk_nodes(c, root_n, out, anims)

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
			resolved = ResourceUID.get_id_path(uid_id).simplify_path()
		else:
			resolved = "UNRESOLVED(%s)" % ms
	else:
		resolved = _resolve_res_path(ms)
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
						resolved = ps.resource_path.simplify_path()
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
	var target_anim = args[2] if args.size() >= 3 else ""
	var render_mode = args[3] if args.size() >= 4 else ""
	var dup_path = args[4] if args.size() >= 5 else ""
	var res_out := {}
	if kind == "project":
		var cf = ConfigFile.new()
		var err = cf.load("res://project.godot")
		var raw_ver = cf.get_value("", "config_version", null) if err == OK else null
		var ver_ok = (typeof(raw_ver) == TYPE_INT and raw_ver == 5)
		var ov_present = FileAccess.file_exists("res://override.cfg")
		var bin_present = FileAccess.file_exists("res://project.binary")
		var custom_ov_paths: Array[String] = []
		var custom_ov_present = false
		var custom_ov_unmeasurable = false
		var ov_valid = true
		var feat_override = false
		var ocf: ConfigFile = null
		if ov_present:
			ocf = ConfigFile.new()
			ov_valid = (ocf.load("res://override.cfg") == OK)
			for sec in ocf.get_sections():
				for k in ocf.get_section_keys(sec):
					var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
					if full_k.begins_with("application/config/name.") or full_k.begins_with("application/run/main_scene."):
						feat_override = true
					if full_k == "application/config/project_settings_override" or full_k.begins_with("application/config/project_settings_override."):
						var raw_ov2 = ocf.get_value(sec, k, "")
						var ov_s2 = str(raw_ov2) if (raw_ov2 is String or raw_ov2 is StringName or raw_ov2 is NodePath) else ""
						if ov_s2 != "":
							custom_ov_present = true
		if err == OK:
			for sec in cf.get_sections():
				for k in cf.get_section_keys(sec):
					var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
					if full_k.begins_with("application/config/name.") or full_k.begins_with("application/run/main_scene."):
						feat_override = true
					if full_k == "application/config/project_settings_override" or full_k.begins_with("application/config/project_settings_override."):
						var raw_ov = cf.get_value(sec, k, "")
						var ov_s = str(raw_ov) if (raw_ov is String or raw_ov is StringName or raw_ov is NodePath) else ""
						if ov_s != "":
							custom_ov_present = true
		for pinfo in ProjectSettings.get_property_list():
			var pn = str(pinfo.get("name", ""))
			if pn.begins_with("application/config/name.") or pn.begins_with("application/run/main_scene."):
				feat_override = true
			if pn == "application/config/project_settings_override" or pn.begins_with("application/config/project_settings_override."):
				var pval = ProjectSettings.get_setting(pn)
				var ps_ov = str(pval) if (pval is String or pval is StringName or pval is NodePath) else ""
				if ps_ov != "":
					custom_ov_present = true
		# Effective desktop-selected custom override ONLY for Play's OVERRIDE_SHA256 fingerprint & validity:
		# Stock Godot loads ONLY the single pre-custom selector (CUA_ACTIVE_CUSTOM_OV); any selector written
		# inside that loaded file is ignored by stock and must NOT penalize Play (though Settings still flags it).
		var eff_ov_raw = ProjectSettings.get_setting_with_override("application/config/project_settings_override")
		var eff_ov_s = str(eff_ov_raw) if (eff_ov_raw is String or eff_ov_raw is StringName or eff_ov_raw is NodePath) else ""
		if eff_ov_s != "":
			custom_ov_present = true
		var env_sel_ov = OS.get_environment("CUA_ACTIVE_CUSTOM_OV")
		if env_sel_ov != "":
			custom_ov_present = true
			var erp = _resolve_res_path(env_sel_ov)
			if not custom_ov_paths.has(erp):
				custom_ov_paths.append(erp)
		for cov_path in custom_ov_paths:
			if cov_path.begins_with("res://"):
				if FileAccess.file_exists(cov_path):
					var cocf = ConfigFile.new()
					if cocf.load(cov_path) != OK:
						ov_valid = false
					for sec in cocf.get_sections():
						for k in cocf.get_section_keys(sec):
							var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
							if full_k.begins_with("application/config/name.") or full_k.begins_with("application/run/main_scene."):
								feat_override = true
			else:
				custom_ov_unmeasurable = true
		if custom_ov_paths.size() > 0:
			res_out["custom_override_paths"] = custom_ov_paths
		if custom_ov_unmeasurable:
			res_out["custom_override_unmeasurable"] = true
		var any_override = ov_present or bin_present or feat_override or custom_ov_present
		res_out["override_cfg"] = any_override
		res_out["config_valid"] = (err == OK) and ver_ok and ov_valid
		res_out["ok"] = (err == OK) and ver_ok and ov_valid
		# Read effective ProjectSettings whenever project.godot itself loaded (even if override.cfg is malformed, matching stock runtime!)
		if err == OK:
			var ps_name = ProjectSettings.get_setting_with_override("application/config/name")
			if ps_name != null and not (ps_name is String or ps_name is StringName):
				res_out["project_name"] = "INVALID(%s)" % str(ps_name)
			elif ps_name != null and str(ps_name) != "":
				res_out["project_name"] = str(ps_name)
			else:
				res_out["project_name"] = null

			var ps_ms = ProjectSettings.get_setting_with_override("application/run/main_scene")
			if ps_ms != null and not (ps_ms is String or ps_ms is StringName):
				res_out["main_scene"] = "INVALID(%s)" % str(ps_ms)
				res_out["main_scene_loadable"] = false
			elif ps_ms != null and str(ps_ms) != "":
				var rr = _resolve_main_scene(ps_ms)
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
		# Check ONLY actually loaded config sources (project.godot when project.binary absent, override.cfg,
		# the single actually selected custom override from CUA_ACTIVE_CUSTOM_OV, and loaded ProjectSettings).
		var has_explicit_bus = false
		var has_feature_bus_override = false
		var bus_cfgs: Array[String] = []
		if not FileAccess.file_exists("res://project.binary"):
			bus_cfgs.append("res://project.godot")
		if FileAccess.file_exists("res://override.cfg"):
			bus_cfgs.append("res://override.cfg")
		var active_bov = OS.get_environment("CUA_ACTIVE_CUSTOM_OV")
		if active_bov != "":
			var brp = _resolve_res_path(active_bov)
			if brp.begins_with("res://") and not bus_cfgs.has(brp):
				bus_cfgs.append(brp)
		for cfg_p in bus_cfgs:
			var bcf = ConfigFile.new()
			if FileAccess.file_exists(cfg_p):
				var _berr = bcf.load(cfg_p)
				for sec in bcf.get_sections():
					for k in bcf.get_section_keys(sec):
						var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
						if full_k == "audio/buses/default_bus_layout":
							has_explicit_bus = true
						elif full_k.begins_with("audio/buses/default_bus_layout."):
							has_explicit_bus = true
							has_feature_bus_override = true
		for bpinfo in ProjectSettings.get_property_list():
			var bpn = str(bpinfo.get("name", ""))
			if bpn.begins_with("audio/buses/default_bus_layout."):
				has_explicit_bus = true
				has_feature_bus_override = true
		var raw_bus_val = ProjectSettings.get_setting_with_override("audio/buses/default_bus_layout")
		var eff_bus_path = str(raw_bus_val) if (raw_bus_val is String or raw_bus_val is StringName) else ""
		var expected_path = ("res://" + rel).simplify_path()
		var eff_norm = _resolve_res_path(eff_bus_path) if eff_bus_path != "" else ""
		var layout_is_active = (not has_feature_bus_override) and ((eff_norm == expected_path) or (eff_bus_path == "" and (not has_explicit_bus) and expected_path == "res://default_bus_layout.tres"))
		res_out["active_layout"] = "FEATURE_OVERRIDE" if has_feature_bus_override else (eff_norm if eff_norm != "" else ("EMPTY_EXPLICIT" if has_explicit_bus else "res://default_bus_layout.tres"))
		res_out["layout_is_active"] = layout_is_active
		var def_rv = AudioEffectReverb.new()
		# Capture AudioServer startup state BEFORE calling set_bus_layout()
		var startup_buses := []
		for sbi in range(AudioServer.bus_count):
			var sbname = str(AudioServer.get_bus_name(sbi))
			var sbypass = AudioServer.is_bus_bypassing_effects(sbi)
			var smute = AudioServer.is_bus_mute(sbi)
			var ssolo = AudioServer.is_bus_solo(sbi)
			var ssend = str(AudioServer.get_bus_send(sbi))
			var svol = AudioServer.get_bus_volume_db(sbi)
			var svol_ok = is_finite(svol) and absf(svol) <= 1e-5
			var seff_objs := []
			for sei in range(AudioServer.get_bus_effect_count(sbi)):
				var sef = AudioServer.get_bus_effect(sbi, sei)
				var sec = sef.get_class() if sef != null else "NULL"
				var sen = AudioServer.is_bus_effect_enabled(sbi, sei)
				var se_d := {"idx": sei, "class": sec, "enabled": sen}
				if sef is AudioEffectReverb:
					var rv_ok = (
						absf(sef.predelay_msec - def_rv.predelay_msec) <= 1e-5
						and absf(sef.predelay_feedback - def_rv.predelay_feedback) <= 1e-5
						and absf(sef.room_size - def_rv.room_size) <= 1e-5
						and absf(sef.damping - def_rv.damping) <= 1e-5
						and absf(sef.spread - def_rv.spread) <= 1e-5
						and absf(sef.hipass - def_rv.hipass) <= 1e-5
						and absf(sef.dry - def_rv.dry) <= 1e-5
						and absf(sef.wet - def_rv.wet) <= 1e-5
					)
					se_d["reverb_defaults_ok"] = rv_ok
				seff_objs.append(se_d)
			startup_buses.append({"idx": sbi, "name": sbname, "bypass": sbypass, "mute": smute, "solo": ssolo, "send": ssend, "vol_db": svol if is_finite(svol) else "NONFINITE", "vol_ok": svol_ok, "effects": seff_objs})
		res_out["startup_buses"] = startup_buses
		var has_remap_sidecar = FileAccess.file_exists(expected_path + ".remap")
		var has_trans_remap = _has_translation_remap(expected_path)
		var r = null
		if (not has_remap_sidecar) and (not has_trans_remap):
			printerr("CUA_BUS_LOAD_BEGIN")
			r = ResourceLoader.load(expected_path, "", ResourceLoader.CACHE_MODE_IGNORE)
			printerr("CUA_BUS_LOAD_END")
			if r != null and r.resource_path != "" and r.resource_path.simplify_path() != expected_path:
				has_trans_remap = true
				r = null
		if r is AudioBusLayout:
			AudioServer.set_bus_layout(r)
			res_out["ok"] = true
			var parts: Array[String] = []
			var buses := []
			for bi in range(AudioServer.bus_count):
				var bname = str(AudioServer.get_bus_name(bi))
				var bypass = AudioServer.is_bus_bypassing_effects(bi)
				var bmute = AudioServer.is_bus_mute(bi)
				var bsolo = AudioServer.is_bus_solo(bi)
				var bsend = str(AudioServer.get_bus_send(bi))
				var bvol = AudioServer.get_bus_volume_db(bi)
				var bvol_ok = is_finite(bvol) and absf(bvol) <= 1e-5
				var effs: Array[String] = []
				var eff_objs := []
				for ei in range(AudioServer.get_bus_effect_count(bi)):
					var ef = AudioServer.get_bus_effect(bi, ei)
					var ec = ef.get_class() if ef != null else "NULL"
					var en = AudioServer.is_bus_effect_enabled(bi, ei)
					effs.append("eff%d:%s(enabled=%s)" % [ei, ec, "true" if en else "false"])
					var ef_d := {"idx": ei, "class": ec, "enabled": en}
					if ef is AudioEffectReverb:
						var rv_ok2 = (
							absf(ef.predelay_msec - def_rv.predelay_msec) <= 1e-5
							and absf(ef.predelay_feedback - def_rv.predelay_feedback) <= 1e-5
							and absf(ef.room_size - def_rv.room_size) <= 1e-5
							and absf(ef.damping - def_rv.damping) <= 1e-5
							and absf(ef.spread - def_rv.spread) <= 1e-5
							and absf(ef.hipass - def_rv.hipass) <= 1e-5
							and absf(ef.dry - def_rv.dry) <= 1e-5
							and absf(ef.wet - def_rv.wet) <= 1e-5
						)
						ef_d["reverb_defaults_ok"] = rv_ok2
					eff_objs.append(ef_d)
				buses.append({"idx": bi, "name": bname, "bypass": bypass, "mute": bmute, "solo": bsolo, "send": bsend, "vol_db": bvol if is_finite(bvol) else "NONFINITE", "vol_ok": bvol_ok, "effects": eff_objs})
				if bi == 0 and bname == "Master" and (not bypass) and (not bmute) and (not bsolo) and bvol_ok and effs.is_empty():
					continue
				parts.append("%d:%s(bypass=%s,mute=%s,vol_ok=%s,send=%s)[%s]" % [bi, bname, "true" if bypass else "false", "true" if bmute else "false", "true" if bvol_ok else "false", bsend, ",".join(effs)])
			res_out["bus_layout"] = "; ".join(parts)
			res_out["buses"] = buses
		else:
			res_out["ok"] = false
			res_out["bus_layout"] = "TRANSLATION_REMAPPED" if has_trans_remap else ("REMAPPED_FILE" if has_remap_sidecar else ("INVALID_ROOT(%s)" % (r.get_class() if r != null else "null")))
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "export_presets":
		var cf = ConfigFile.new()
		var err = cf.load("res://" + rel)
		var has_linux = false
		var presets := []
		var contiguous_ok = false
		if err == OK:
			var seen_indices: Array[int] = []
			var bad_preset_sec = false
			for sec in cf.get_sections():
				if sec.begins_with("preset.") and not sec.ends_with(".options"):
					var tail = sec.substr(7)
					if not tail.is_valid_int() or int(tail) < 0 or str(int(tail)) != tail:
						bad_preset_sec = true
						break
					seen_indices.append(int(tail))
			seen_indices.sort()
			if (not bad_preset_sec) and (not seen_indices.is_empty()):
				contiguous_ok = true
				for i in range(seen_indices.size()):
					if seen_indices[i] != i:
						contiguous_ok = false
						break
			if contiguous_ok:
				for pidx in seen_indices:
					var sec = "preset.%d" % pidx
					var plat = cf.get_value(sec, "platform", "")
					var pname = cf.get_value(sec, "name", "")
					var plat_ok = (plat is String or plat is StringName) and str(plat) == "Linux"
					var name_ok = (pname is String or pname is StringName) and str(pname) != ""
					presets.append({"section": sec, "name": str(pname), "platform": str(plat)})
					if plat_ok and name_ok:
						has_linux = true
		res_out["ok"] = (err == OK)
		res_out["has_linux"] = has_linux and contiguous_ok
		res_out["presets"] = presets
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "import_cfg":
		res_out["probe_ok"] = true
		var cf = ConfigFile.new()
		var err = cf.load("res://" + rel)
		res_out["ok"] = (err == OK)
		if err == OK:
			var imp_name = str(cf.get_value("remap", "importer", ""))
			res_out["importer"] = imp_name
			var mip_param = cf.get_value("params", "mipmaps/generate", null)
			var rpath = str(cf.get_value("remap", "path", ""))
			res_out["mipmaps_param"] = (mip_param is bool and mip_param)
			res_out["mipmaps_param_typed"] = (mip_param is bool)
			res_out["remap_path"] = rpath
			var prod_ok = false
			var prod_is_ctex = false
			var prod_mips = false
			var content_ok = false
			var eff_prod_path = ""
			var source_path = "res://" + rel.trim_suffix(".import")
			var has_src_remap = FileAccess.file_exists(source_path + ".remap")
			var cfg_decl_path := ""
			if cf.has_section("remap"):
				for rk in cf.get_section_keys("remap"):
					var rks = str(rk)
					if rks == "path":
						cfg_decl_path = str(cf.get_value("remap", rk, ""))
						break
					elif rks.begins_with("path."):
						var feat = rks.substr(5)
						if OS.has_feature(feat):
							cfg_decl_path = str(cf.get_value("remap", rk, ""))
							break
			if (not has_src_remap) and cfg_decl_path != "" and FileAccess.file_exists(cfg_decl_path) and FileAccess.file_exists(source_path):
				var tr = ResourceLoader.load(source_path, "", ResourceLoader.CACHE_MODE_IGNORE)
				if tr is Texture2D:
					if tr is CompressedTexture2D:
						eff_prod_path = str(tr.load_path)
						prod_is_ctex = eff_prod_path.to_lower().ends_with(".ctex") and (_resolve_res_path(eff_prod_path) == _resolve_res_path(cfg_decl_path))
					elif tr.resource_path != "":
						eff_prod_path = str(tr.resource_path)
					var img = tr.get_image()
					if prod_is_ctex and img != null and img.get_width() > 0 and img.get_height() > 0:
						prod_ok = true
						prod_mips = img.has_mipmaps()
						var cmp_img: Image = img.duplicate()
						if cmp_img.is_compressed():
							cmp_img.decompress()
						var ref_src_path = ProjectSettings.globalize_path("res://_cua_seed_source.png")
						if not FileAccess.file_exists("res://_cua_seed_source.png"):
							ref_src_path = ProjectSettings.globalize_path(source_path)
						var src_img = Image.load_from_file(ref_src_path)
						if (
							src_img != null
							and tr.get_width() == src_img.get_width()
							and tr.get_height() == src_img.get_height()
							and cmp_img.get_width() == src_img.get_width()
							and cmp_img.get_height() == src_img.get_height()
						):
							var w = src_img.get_width()
							var h = src_img.get_height()
							var ref_col = src_img.get_pixel(0, 0)
							var raw_bytes = cmp_img.get_data()
							var fmt = cmp_img.get_format()
							var mcount = cmp_img.get_mipmap_count() if cmp_img.has_mipmaps() else 0
							var all_lv_ok = true
							for lv in range(mcount + 1):
								var mw = maxi(1, w >> lv)
								var mh = maxi(1, h >> lv)
								var lv_img: Image = cmp_img
								if lv > 0:
									var m_off = cmp_img.get_mipmap_offset(lv)
									var m_end = cmp_img.get_mipmap_offset(lv + 1) if lv < mcount else raw_bytes.size()
									var m_sz = m_end - m_off
									if m_off < 0 or m_sz <= 0 or m_end > raw_bytes.size():
										all_lv_ok = false
										break
									lv_img = Image.create_from_data(mw, mh, false, fmt, raw_bytes.slice(m_off, m_end))
									if lv_img != null and lv_img.is_compressed():
										lv_img.decompress()
								if lv_img == null or lv_img.get_width() != mw or lv_img.get_height() != mh:
									all_lv_ok = false
									break
								var tot_err := 0.0
								var max_err := 0.0
								var finite_ok := true
								for py in range(mh):
									for px in range(mw):
										var c1 = lv_img.get_pixel(px, py)
										if not (is_finite(c1.r) and is_finite(c1.g) and is_finite(c1.b) and is_finite(c1.a)):
											finite_ok = false
											break
										var c2 = src_img.get_pixel(px, py) if lv == 0 else ref_col
										var derr = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), maxf(absf(c1.b - c2.b), absf(c1.a - c2.a)))
										max_err = maxf(max_err, derr)
										tot_err += absf(c1.r - c2.r) + absf(c1.g - c2.g) + absf(c1.b - c2.b) + absf(c1.a - c2.a)
									if not finite_ok:
										break
								var mean_err = tot_err / float(mw * mh * 4)
								if (not finite_ok) or (not is_finite(mean_err)) or (not is_finite(max_err)) or mean_err > 0.005 or max_err > 0.01:
									all_lv_ok = false
									break
							content_ok = all_lv_ok
			res_out["product_loadable"] = prod_ok
			res_out["product_is_ctex"] = prod_is_ctex
			res_out["effective_product_path"] = eff_prod_path
			res_out["product_mipmaps"] = prod_mips
			res_out["product_content_ok"] = content_ok
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "tscn":
		var exp_sc = ("res://" + rel).simplify_path()
		var sc_empty = (not FileAccess.file_exists(exp_sc)) or (FileAccess.get_file_as_string(exp_sc).strip_edges() == "")
		var sc_remapped = sc_empty or FileAccess.file_exists(exp_sc + ".remap") or FileAccess.file_exists(exp_sc + ".import") or _has_translation_remap(exp_sc)
		printerr("CUA_TSCN_LOAD_BEGIN")
		var ps = null if sc_remapped else ResourceLoader.load(exp_sc, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
		printerr("CUA_TSCN_LOAD_END")
		if ps is PackedScene and ps.resource_path.simplify_path() == exp_sc:
			var st: SceneState = ps.get_state()
			var base_scene_paths: Array[String] = [exp_sc]
			var cur_st: SceneState = st
			var bdepth := 0
			while cur_st != null and bdepth < 16:
				var bst: SceneState = cur_st.get_base_scene_state()
				if bst == null and cur_st.get_node_count() > 0:
					var rinst = cur_st.get_node_instance(0)
					if rinst is PackedScene:
						if rinst.resource_path != "":
							var brp = rinst.resource_path.simplify_path()
							if not base_scene_paths.has(brp):
								base_scene_paths.append(brp)
						bst = rinst.get_state()
				elif bst != null and bst.get_path() != "":
					var brp2 = bst.get_path().simplify_path()
					if not base_scene_paths.has(brp2):
						base_scene_paths.append(brp2)
				cur_st = bst
				bdepth += 1
			var conns := []
			var conn_objs := []
			_collect_state_conns(st, conns, conn_objs, {})
			conns.sort()
			var state_insts := {}
			_collect_state_instances(st, state_insts, {})
			var state_scripts := {}
			_collect_state_scripts(st, state_scripts, {})
			_neutralize_state_scripts(st, {})
			var inst = ps.instantiate()
			if inst != null:
				var script_bind_ok := true
				for ni in range(st.get_node_count()):
					for pi in range(st.get_node_property_count(ni)):
						if st.get_node_property_name(ni, pi) == &"script":
							var pval = st.get_node_property_value(ni, pi)
							if pval != null:
								var np = st.get_node_path(ni)
								var target = inst.get_node_or_null(np)
								if target == null or target.get_script() == null:
									script_bind_ok = false
				var rt_box_conns := []
				var box_n = inst.get_node_or_null("Box")
				if box_n != null and box_n.has_signal("mouse_entered"):
					for rc in box_n.get_signal_connection_list("mouse_entered"):
						var cb: Callable = rc["callable"]
						rt_box_conns.append({
							"target_is_root": (cb.get_object() == inst),
							"method": str(cb.get_method()),
							"flags": int(rc["flags"]),
							"valid": cb.is_valid(),
							"binds_count": cb.get_bound_arguments_count(),
							"unbinds": cb.get_unbound_arguments_count(),
						})
				var saved_tree := []
				_walk_saved_paths(inst, inst, saved_tree)
				_pending_saved_tree = saved_tree
				_pending_state_scripts = state_scripts
				_pending_pre_entry_xform = {}
				for p3_name in ["Cube", "Floor"]:
					var p3_n = inst.get_node_or_null(p3_name)
					if p3_n is Node3D:
						_pending_pre_entry_xform[p3_name] = {"pos": p3_n.position, "basis": p3_n.basis}
				_disable_runtime_mutators(inst, rel == "anim_scene.tscn")
				_pending_render_mode = render_mode
				_pending_dup_path = dup_path
				if render_mode == "dup" and (dup_path == "" or inst.get_node_or_null(dup_path) == null):
					_pending_render_mode = ""
				_pending_render_stage = 0
				_pending_render_res = {}
				root.add_child(inst)
				if _pending_render_mode == "dup":
					var t_hide = inst.get_node_or_null("Title")
					if t_hide is CanvasItem:
						t_hide.set_meta("_cua_was_vis", t_hide.visible)
						t_hide.visible = false
				_pending_inst = inst
				_pending_conns = conns
				_pending_conn_objs = conn_objs
				_pending_state_insts = state_insts
				var ap_n = inst.get_node_or_null("AnimPlayer")
				var mv_n = inst.get_node_or_null("Mover")
				if ap_n is AnimationPlayer and mv_n is CanvasItem:
					var pick_anim := ""
					if target_anim != "" and ap_n.has_animation(target_anim):
						pick_anim = target_anim
					else:
						var anames = Array(ap_n.get_animation_list())
						anames.sort()
						for anm in anames:
							var s_anm = str(anm)
							if s_anm != "RESET" and not s_anm.ends_with("/RESET"):
								pick_anim = s_anm
								break
					if pick_anim != "":
						_pending_auto_ap = ap_n
						_pending_auto_mover = mv_n
						_pending_auto_anim = pick_anim
						_pending_auto_pts = {}
						_pending_auto_max_err = 0.0
						_pending_auto_ticks = 0
						_pending_auto_is_phys = (int(ap_n.callback_mode_process) == 0)
						_pending_auto_hz = float(Engine.physics_ticks_per_second) if _pending_auto_is_phys else 60.0
						if _pending_auto_hz < 1.0:
							_pending_auto_hz = 60.0
						_pending_auto_done = false
						_pending_auto_wait = 0
						_pending_auto_step = 0
						ap_n.stop()
						ap_n.play(pick_anim)
				inst.set_meta("_cua_script_bind_ok", script_bind_ok)
				inst.set_meta("_cua_rt_box_conns", rt_box_conns)
				inst.set_meta("_cua_base_scene_paths", base_scene_paths)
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

func _step_pending_auto() -> void:
	if _pending_auto_done or _pending_auto_ap == null or _pending_auto_mover == null or _pending_auto_anim == "":
		return
	var cur_t: float = _pending_auto_ap.current_animation_position
	var cur_p: Vector2 = _pending_auto_mover.position
	if _pending_auto_step == 0 and cur_t <= 1e-6:
		_pending_auto_wait += 1
		if _pending_auto_wait <= 3:
			return
	_pending_auto_step += 1
	var hz: float = _pending_auto_hz
	if cur_t > 1e-4 and cur_t <= 2.0 + 1e-3:
		var t_pose: float = minf(cur_t, 1.5)
		var want_x: float = (40.0 + 240.0 * t_pose) if t_pose <= 1.0 else (280.0 - 160.0 * (t_pose - 1.0))
		var tick_err: float = maxf(absf(cur_p.x - want_x), absf(cur_p.y - 60.0))
		_pending_auto_max_err = maxf(_pending_auto_max_err, tick_err)
		_pending_auto_ticks += 1
	for lm_t in [0.25, 0.5, 0.75, 1.0, 1.25, 1.5]:
		var lm_step = int(ceil(1.5 * hz)) if lm_t >= 1.5 else int(round(lm_t * hz))
		var lm_key = str(int(round(lm_t * 60.0)))
		if _pending_auto_step == lm_step:
			_pending_auto_pts[lm_key] = {
				"cur": cur_t,
				"pos": [cur_p.x, cur_p.y],
			}
	var max_steps = int(round(2.0 * hz))
	if cur_t < 1.5 - 1e-4 and _pending_auto_step < max_steps:
		return
	_pending_auto_pts["end"] = {
		"cur": cur_t,
		"pos": [cur_p.x, cur_p.y],
	}
	_pending_auto_res[_pending_auto_anim] = {
		"cur": cur_t,
		"pos": [cur_p.x, cur_p.y],
		"pts": _pending_auto_pts,
		"max_err": _pending_auto_max_err,
		"ticks": _pending_auto_ticks,
		"hz": hz,
		"reached_15": (cur_t >= 1.5 - 1e-4),
	}
	_pending_auto_ap.stop()
	_pending_auto_done = true

func _physics_process(_delta: float) -> bool:
	if _done:
		return true
	if _pending_inst != null and _pending_auto_ap != null and _pending_auto_is_phys and not _pending_auto_done:
		_step_pending_auto()
	return false

func _process(_delta: float) -> bool:
	if _done:
		return true
	if _pending_inst != null:
		_frames += 1
		if _pending_auto_ap != null and _pending_auto_mover != null and _pending_auto_anim != "":
			if _pending_auto_is_phys:
				if not _pending_auto_done:
					if _frames < 150:
						return false
					var ft: float = _pending_auto_ap.current_animation_position
					var fp: Vector2 = _pending_auto_mover.position
					_pending_auto_pts["end"] = {"cur": ft, "pos": [fp.x, fp.y]}
					_pending_auto_res[_pending_auto_anim] = {
						"cur": ft,
						"pos": [fp.x, fp.y],
						"pts": _pending_auto_pts,
						"max_err": _pending_auto_max_err,
						"ticks": _pending_auto_ticks,
						"hz": _pending_auto_hz,
						"reached_15": (ft >= 1.5 - 1e-4),
					}
					_pending_auto_ap.stop()
					_pending_auto_done = true
			else:
				_step_pending_auto()
				if not _pending_auto_done:
					return false
		elif _pending_render_mode != "":
			if _pending_render_stage == 0:
				if _frames < 3:
					return false
				_pending_img_a = root.get_texture().get_image()
				if _pending_img_a != null:
					_pending_render_res["vp_w"] = _pending_img_a.get_width()
					_pending_render_res["vp_h"] = _pending_img_a.get_height()
				if _pending_render_mode == "floor":
					var fn_m = _pending_inst.get_node_or_null("Floor")
					if fn_m is VisualInstance3D:
						_pending_saved_layers = fn_m.layers
						fn_m.layers = 0
				elif _pending_render_mode == "shader":
					var sn_m = _pending_inst.get_node_or_null("ShaderBox")
					if sn_m is VisualInstance3D:
						_pending_saved_layers = sn_m.layers
						var cam_n = _pending_inst.get_node_or_null("Camera3D")
						var cm_ok := true
						if cam_n is Camera3D:
							cm_ok = ((cam_n.cull_mask & sn_m.layers) != 0)
						_pending_render_res["shader_cam_mask_ok"] = cm_ok
						sn_m.layers = 0
				elif _pending_render_mode == "dup" and _pending_dup_path != "":
					var dn_l = _pending_inst.get_node_or_null(_pending_dup_path)
					if dn_l is Label:
						_pending_saved_vc = dn_l.visible_characters
						_pending_saved_vr = dn_l.visible_ratio
						_pending_render_res["dup_orig_vc"] = _pending_saved_vc
						_pending_render_res["dup_orig_vr"] = _pending_saved_vr
						dn_l.visible_ratio = 0.0
				_pending_render_stage = 1
				_frames = 0
				return false
			elif _pending_render_stage == 1:
				if _frames < 2:
					return false
				var img_b = root.get_texture().get_image()
				var diff_d = _count_diff_pixels(_pending_img_a, img_b)
				if _pending_render_mode == "floor":
					_pending_img_b = img_b
					_pending_render_res["floor_px"] = diff_d["changed"]
					_pending_render_res["floor_w"] = diff_d["w"]
					_pending_render_res["floor_h"] = diff_d["h"]
					var fn_r = _pending_inst.get_node_or_null("Floor")
					if fn_r is VisualInstance3D:
						fn_r.layers = _pending_saved_layers
					var cn_m = _pending_inst.get_node_or_null("Cube")
					if cn_m is VisualInstance3D:
						_pending_saved_layers = cn_m.layers
						cn_m.layers = 0
					_pending_render_stage = 2
					_frames = 0
					return false
				elif _pending_render_mode == "shader":
					_pending_render_res["shader_px"] = diff_d["changed"]
					_pending_render_res["shader_green_px"] = diff_d["green"]
					var sn_r = _pending_inst.get_node_or_null("ShaderBox")
					if sn_r is VisualInstance3D:
						sn_r.layers = _pending_saved_layers
				elif _pending_render_mode == "dup" and _pending_dup_path != "":
					_pending_img_c = img_b
					var dn_r = _pending_inst.get_node_or_null(_pending_dup_path)
					if dn_r is Label:
						var vp_d: Viewport = dn_r.get_viewport()
						var vrect_d: Rect2 = vp_d.get_visible_rect() if vp_d != null else Rect2(0, 0, float(img_b.get_width()), float(img_b.get_height()))
						var dxf: Transform2D = dn_r.get_global_transform_with_canvas()
						var drect := Rect2(dxf * Vector2.ZERO, Vector2.ZERO).expand(dxf * Vector2(dn_r.size.x, 0.0)).expand(dxf * Vector2(0.0, dn_r.size.y)).expand(dxf * dn_r.size)
						var dsx: float = float(img_b.get_width()) / maxf(1.0, vrect_d.size.x)
						var dsy: float = float(img_b.get_height()) / maxf(1.0, vrect_d.size.y)
						var d_img_rect := Rect2(
							(drect.position.x - vrect_d.position.x) * dsx,
							(drect.position.y - vrect_d.position.y) * dsy,
							drect.size.x * dsx,
							drect.size.y * dsy
						)
						var d_in = _count_diff_in_rect(_pending_img_a, img_b, d_img_rect)
						_pending_render_res["dup_px"] = d_in["changed"]
						_pending_render_res["dup_w"] = d_in["w"]
						_pending_render_res["dup_h"] = d_in["h"]
						_pending_render_res["dup_out"] = d_in["outside"]
						_pending_render_res["dup_rect"] = d_img_rect
						var rl = Label.new()
						rl.auto_translate_mode = Node.AUTO_TRANSLATE_MODE_DISABLED
						rl.text = dn_r.text
						rl.uppercase = dn_r.uppercase
						rl.horizontal_alignment = dn_r.horizontal_alignment
						rl.vertical_alignment = dn_r.vertical_alignment
						rl.size = dn_r.size
						rl.position = drect.position
						var ref_fsz: int = dn_r.label_settings.font_size if dn_r.label_settings != null else dn_r.get_theme_font_size("font_size")
						var ref_col: Color = dn_r.label_settings.font_color if dn_r.label_settings != null else dn_r.get_theme_color("font_color")
						rl.add_theme_font_size_override("font_size", ref_fsz)
						rl.add_theme_color_override("font_color", Color(ref_col.r, ref_col.g, ref_col.b, 1.0))
						_pending_ref_lbl = rl
						root.add_child(rl)
						_pending_render_stage = 2
						_frames = 0
						return false
			elif _pending_render_stage == 2:
				if _frames < 2:
					return false
				if _pending_render_mode == "dup" and _pending_dup_path != "":
					var img_ref_l = root.get_texture().get_image()
					var ref_d = _count_diff_pixels(img_ref_l, _pending_img_c)
					_pending_render_res["ref_dup_px"] = ref_d["changed"]
					_pending_render_res["ref_dup_w"] = ref_d["w"]
					_pending_render_res["ref_dup_h"] = ref_d["h"]
					if _pending_render_res.has("dup_rect"):
						_pending_render_res["dup_iou"] = _mask_iou(_pending_img_a, img_ref_l, _pending_img_c, _pending_render_res["dup_rect"])
					if _pending_ref_lbl != null:
						root.remove_child(_pending_ref_lbl)
						_pending_ref_lbl.free()
						_pending_ref_lbl = null
					var dn_r2 = _pending_inst.get_node_or_null(_pending_dup_path)
					if dn_r2 is Label:
						dn_r2.visible_ratio = _pending_saved_vr
						dn_r2.visible_characters = _pending_saved_vc
					var t_rest = _pending_inst.get_node_or_null("Title")
					if t_rest is CanvasItem and t_rest.has_meta("_cua_was_vis"):
						t_rest.visible = bool(t_rest.get_meta("_cua_was_vis"))
				elif _pending_render_mode == "floor":
					var img_c = root.get_texture().get_image()
					_pending_img_c = img_c
					var diff_c = _count_diff_pixels(_pending_img_a, img_c)
					_pending_render_res["cube_px"] = diff_c["changed"]
					_pending_render_res["cube_w"] = diff_c["w"]
					_pending_render_res["cube_h"] = diff_c["h"]
					_pending_render_res["cube_cx"] = diff_c["cx"]
					_pending_render_res["cube_cy"] = diff_c["cy"]
					var cn_r = _pending_inst.get_node_or_null("Cube")
					if cn_r is MeshInstance3D:
						var rc = MeshInstance3D.new()
						var bm = BoxMesh.new()
						bm.size = cn_r.mesh.size if (cn_r.mesh is BoxMesh) else Vector3(1.2, 1.2, 1.2)
						rc.mesh = bm
						var rmat = StandardMaterial3D.new()
						rmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
						rmat.albedo_color = Color(1.0, 0.0, 1.0, 1.0)
						rc.material_override = rmat
						rc.global_transform = cn_r.global_transform
						_pending_ref_cube = rc
						root.add_child(rc)
						_pending_render_stage = 3
						_frames = 0
						return false
					elif cn_r is VisualInstance3D:
						cn_r.layers = _pending_saved_layers
			elif _pending_render_stage == 3:
				if _frames < 2:
					return false
				var img_rc = root.get_texture().get_image()
				var diff_rc = _count_diff_pixels(img_rc, _pending_img_c)
				_pending_render_res["ref_cube_px"] = diff_rc["changed"]
				_pending_render_res["ref_cube_w"] = diff_rc["w"]
				_pending_render_res["ref_cube_h"] = diff_rc["h"]
				_pending_render_res["ref_cube_cx"] = diff_rc["cx"]
				_pending_render_res["ref_cube_cy"] = diff_rc["cy"]
				var icov = _cube_interior_coverage(_pending_img_a, img_rc, _pending_img_c)
				_pending_render_res["cube_int_tot"] = icov["interior"]
				_pending_render_res["cube_int_cov"] = icov["covered"]
				if _pending_ref_cube != null:
					root.remove_child(_pending_ref_cube)
					_pending_ref_cube.free()
					_pending_ref_cube = null
				var cn_r2 = _pending_inst.get_node_or_null("Cube")
				if cn_r2 is VisualInstance3D:
					cn_r2.layers = _pending_saved_layers
				# Stage 4 & 5: Measure Floor opacity against black/white probe plane directly beneath Floor
				var fp = MeshInstance3D.new()
				var pm = PlaneMesh.new()
				pm.size = Vector2(24.0, 24.0)
				fp.mesh = pm
				var fmat = StandardMaterial3D.new()
				fmat.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
				fmat.albedo_color = Color(0.0, 0.0, 0.0, 1.0)
				fp.material_override = fmat
				fp.position = Vector3(0.0, -0.15, 0.0)
				_pending_flr_bg = fp
				root.add_child(fp)
				_pending_render_stage = 4
				_frames = 0
				return false
			elif _pending_render_stage == 4:
				if _frames < 2:
					return false
				_pending_img_flr_blk = root.get_texture().get_image()
				if _pending_flr_bg != null and _pending_flr_bg.material_override is StandardMaterial3D:
					_pending_flr_bg.material_override.albedo_color = Color(1.0, 1.0, 1.0, 1.0)
				_pending_render_stage = 5
				_frames = 0
				return false
			elif _pending_render_stage == 5:
				if _frames < 2:
					return false
				var img_flr_wht = root.get_texture().get_image()
				_pending_render_res["floor_bleed"] = _floor_opacity_bleed(_pending_img_a, _pending_img_b, _pending_img_c, _pending_img_flr_blk, img_flr_wht)
				if _pending_flr_bg != null:
					root.remove_child(_pending_flr_bg)
					_pending_flr_bg.free()
					_pending_flr_bg = null
				var cam_z = _pending_inst.get_node_or_null("Camera3D")
				if not (cam_z is Camera3D):
					cam_z = root.get_camera_3d()
				if cam_z is Camera3D:
					_pending_saved_cam = cam_z
					_pending_saved_cam_xf = cam_z.transform
					var cdir: Vector3 = cam_z.position.normalized() if cam_z.position.length() > 0.1 else Vector3(0.6, 0.52, 0.6).normalized()
					cam_z.position = cdir * 18.0
					cam_z.look_at(Vector3.ZERO, Vector3.UP)
					_pending_render_stage = 6
					_frames = 0
					return false
			elif _pending_render_stage == 6:
				if _frames < 2:
					return false
				_pending_img_far_a = root.get_texture().get_image()
				var fn_z = _pending_inst.get_node_or_null("Floor")
				if fn_z is VisualInstance3D:
					_pending_saved_layers = fn_z.layers
					fn_z.layers = 0
				_pending_render_stage = 7
				_frames = 0
				return false
			elif _pending_render_stage == 7:
				if _frames < 2:
					return false
				var img_far_b = root.get_texture().get_image()
				var diff_far = _count_diff_pixels(_pending_img_far_a, img_far_b)
				_pending_render_res["floor_far_px"] = diff_far["changed"]
				var fn_z2 = _pending_inst.get_node_or_null("Floor")
				if fn_z2 is VisualInstance3D:
					fn_z2.layers = _pending_saved_layers
				var cn_z = _pending_inst.get_node_or_null("Cube")
				if cn_z is VisualInstance3D:
					_pending_saved_layers = cn_z.layers
					cn_z.layers = 0
					_pending_render_stage = 8
					_frames = 0
					return false
				if _pending_saved_cam != null:
					_pending_saved_cam.transform = _pending_saved_cam_xf
					_pending_saved_cam = null
			elif _pending_render_stage == 8:
				if _frames < 2:
					return false
				_pending_img_far_no_cube = root.get_texture().get_image()
				var diff_cf = _count_diff_pixels(_pending_img_far_a, _pending_img_far_no_cube)
				_pending_render_res["cube_far_px"] = diff_cf["changed"]
				var cn_z2 = _pending_inst.get_node_or_null("Cube")
				if cn_z2 is MeshInstance3D:
					var rc2 = MeshInstance3D.new()
					var bm2 = BoxMesh.new()
					bm2.size = cn_z2.mesh.size if (cn_z2.mesh is BoxMesh) else Vector3(1.2, 1.2, 1.2)
					rc2.mesh = bm2
					var rmat2 = StandardMaterial3D.new()
					rmat2.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
					rmat2.albedo_color = Color(1.0, 0.0, 1.0, 1.0)
					rc2.material_override = rmat2
					rc2.global_transform = cn_z2.global_transform
					_pending_ref_cube = rc2
					root.add_child(rc2)
					_pending_render_stage = 9
					_frames = 0
					return false
				elif cn_z2 is VisualInstance3D:
					cn_z2.layers = _pending_saved_layers
				if _pending_saved_cam != null:
					_pending_saved_cam.transform = _pending_saved_cam_xf
					_pending_saved_cam = null
			else:
				if _frames < 2:
					return false
				var img_far_rc = root.get_texture().get_image()
				var diff_rcf = _count_diff_pixels(img_far_rc, _pending_img_far_no_cube)
				_pending_render_res["ref_cube_far_px"] = diff_rcf["changed"]
				if _pending_ref_cube != null:
					root.remove_child(_pending_ref_cube)
					_pending_ref_cube.free()
					_pending_ref_cube = null
				var cn_z3 = _pending_inst.get_node_or_null("Cube")
				if cn_z3 is VisualInstance3D:
					cn_z3.layers = _pending_saved_layers
				if _pending_saved_cam != null:
					_pending_saved_cam.transform = _pending_saved_cam_xf
					_pending_saved_cam = null
		elif _frames < 2:
			return false
		var nodes := []
		var anims := {}
		_walk_nodes(_pending_inst, _pending_inst, nodes, anims)
		var res_out := {
			"ok": true,
			"script_bind_ok": bool(_pending_inst.get_meta("_cua_script_bind_ok", true)),
			"base_scene_paths": _pending_inst.get_meta("_cua_base_scene_paths", []),
			"saved_tree": _pending_saved_tree,
			"nodes": nodes,
			"anims": anims,
			"connections": _pending_conns,
			"conn_objs": _pending_conn_objs,
			"rt_box_conns": _pending_inst.get_meta("_cua_rt_box_conns", []),
		}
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

_CUA_CHECK_SIGNAL_GD = r'''extends SceneTree

func _init() -> void:
	var args = OS.get_cmdline_user_args()
	if args.size() < 2:
		quit(2)
		return
	var script_path = args[0]
	var method_name = args[1]
	var test_construct = (args.size() >= 3 and args[2] == "construct")
	var has_remap = FileAccess.file_exists(script_path + ".remap")
	var phys_src = FileAccess.get_file_as_string(script_path) if FileAccess.file_exists(script_path) else ""
	printerr("CUA_GDMETA_BEGIN")
	var scr = ResourceLoader.load(script_path, "Script", ResourceLoader.CACHE_MODE_IGNORE)
	var ok = false
	var base_t := "RefCounted"
	var init_ok := false
	var loaded := false
	var has_base_scr := false
	var src_match = (not has_remap) and (phys_src != "") and (scr is Script) and (scr.source_code == phys_src)
	if scr is Script and scr.can_instantiate() and src_match:
		loaded = true
		base_t = str(scr.get_instance_base_type())
		has_base_scr = (scr.get_base_script() != null)
		var base_ok = (base_t == "Node2D" or ClassDB.is_parent_class("Node2D", base_t))
		var method_ok = false
		var has_own_init := false
		var own_init_req := 0
		for m in scr.get_script_method_list():
			var mname = str(m.get("name", ""))
			var margs = m.get("args", [])
			var mdefs = m.get("default_args", [])
			var min_req = margs.size() - mdefs.size()
			if mname == "_init" and not has_own_init:
				has_own_init = true
				own_init_req = min_req
			elif mname == method_name:
				if min_req <= 0:
					method_ok = true
		if test_construct:
			var inst = scr.new()
			if inst != null:
				init_ok = true
				if inst is Object and not (inst is RefCounted):
					inst.free()
			else:
				init_ok = false
		else:
			init_ok = (own_init_req <= 0)
		ok = base_ok and init_ok and method_ok
	printerr("CUA_GDMETA_END")
	print("GD_META:" + JSON.stringify({"loaded": loaded, "base": base_t, "has_base_script": has_base_scr, "init_zero_arg": init_ok, "sig_callable": ok}))
	print("SIG_CALLABLE:" + ("true" if ok else "false"))
	quit(0)
'''

_CUA_CHECK_SCENE_SCRIPTS_GD = r'''extends SceneTree

func _collect_effective_scene_scripts(st: SceneState, out_map: Dictionary, depth: int = 0) -> void:
	if st == null or depth > 16:
		return
	var base_st: SceneState = st.get_base_scene_state()
	if base_st == null and st.get_node_count() > 0:
		var root_inst = st.get_node_instance(0)
		if root_inst is PackedScene:
			base_st = root_inst.get_state()
	if base_st != null:
		_collect_effective_scene_scripts(base_st, out_map, depth + 1)
	for ni in range(st.get_node_count()):
		var np_str = str(st.get_node_path(ni)).trim_prefix("./")
		for pi in range(st.get_node_property_count(ni)):
			if st.get_node_property_name(ni, pi) == &"script":
				var pval = st.get_node_property_value(ni, pi)
				if pval == null:
					out_map.erase(np_str)
				else:
					out_map[np_str] = pval

func _init() -> void:
	var args = OS.get_cmdline_user_args()
	if args.size() < 1:
		print("SCENE_SCRIPTS_RT:false")
		quit(2)
		return
	printerr("CUA_SCRT_BEGIN")
	var ps = ResourceLoader.load("res://" + args[0], "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
	if ps is PackedScene:
		var st: SceneState = ps.get_state()
		var eff_scripts := {}
		_collect_effective_scene_scripts(st, eff_scripts, 0)
		var inst = ps.instantiate()
		if inst != null:
			var bind_ok := true
			var title_ok := false
			for np_str in eff_scripts.keys():
				var pval = eff_scripts[np_str]
				var target = inst if np_str == "." else inst.get_node_or_null(np_str)
				var p_ok := true
				if target == null or target.get_script() == null or (not (pval is Script)) or (not pval.can_instantiate()):
					p_ok = false
				else:
					var srp = str(pval.resource_path)
					if srp.begins_with("res://") and not srp.contains("::"):
						if FileAccess.file_exists(srp + ".remap") or (not FileAccess.file_exists(srp)) or pval.source_code != FileAccess.get_file_as_string(srp):
							p_ok = false
					if p_ok:
						var probe_obj = pval.new()
						if probe_obj == null:
							p_ok = false
						elif probe_obj is Object and not (probe_obj is RefCounted):
							probe_obj.free()
				if not p_ok:
					bind_ok = false
				if np_str == "Title":
					title_ok = p_ok and (target is Label) and (target.get_script() == pval) and (pval.get_base_script() == null)
			inst.free()
			printerr("CUA_SCRT_END")
			print("SCENE_SCRIPTS_RT:" + ("true" if bind_ok else "false"))
			print("TITLE_SCRIPT_RT:" + ("true" if title_ok else "false"))
			quit(0)
			return
	printerr("CUA_SCRT_END")
	print("SCENE_SCRIPTS_RT:false")
	print("TITLE_SCRIPT_RT:false")
	quit(0)
'''

_CUA_CHECK_ANIM_RT_GD = r'''extends SceneTree

var _scene_res: String = ""
var _target_anim: String = ""
var _mode: String = "auto"
var _frames: int = 0
var _play_ticks: int = 0
var _wait_start_ticks: int = 0
var _idle_guard: int = 0
var _is_phys: bool = false
var _hz: float = 60.0
var _stage: int = 0
var _done: bool = false
var _ap: AnimationPlayer = null
var _mv: CanvasItem = null
var _max_err: float = 0.0
var _ticks: int = 0
var _timing_ok: bool = true
var _speed_ok: bool = true

func _initialize() -> void:
	printerr("CUA_ANIM_BEGIN")
	_scene_res = OS.get_environment("CUA_ANIM_SCENE")
	_target_anim = OS.get_environment("CUA_ANIM_TARGET")
	_mode = OS.get_environment("CUA_ANIM_MODE")
	if _mode == "":
		_mode = "auto"
	if _scene_res == "" or _target_anim == "":
		printerr("CUA_ANIM_END")
		print("ANIM_RT_OK:false")
		_done = true
		quit(2)
		return
	var ps = ResourceLoader.load(_scene_res, "PackedScene")
	if ps is PackedScene:
		var inst = ps.instantiate()
		if inst != null:
			root.add_child(inst)
			current_scene = inst
			return
	printerr("CUA_ANIM_END")
	print("ANIM_RT_OK:false")
	_done = true
	quit(0)

func _step_auto_obs() -> bool:
	if _done or _stage != 1 or _ap == null or _mv == null:
		return false
	if (not _ap.active) or absf(_ap.speed_scale - 1.0) > 1e-4:
		_speed_ok = false
	var cur_t: float = _ap.current_animation_position
	var cur_p: Vector2 = _mv.position
	if _play_ticks == 0 and cur_t <= 1e-6:
		_wait_start_ticks += 1
		if _wait_start_ticks <= 3:
			return false
		_timing_ok = false
	_play_ticks += 1
	var hz: float = _hz
	var sim_t: float = float(_play_ticks) / hz
	var target_ticks: int = int(ceil(1.5 * hz))
	var time_tol: float = maxf(0.05, 1.5 / hz)
	if _play_ticks <= target_ticks:
		if absf(cur_t - sim_t) > time_tol:
			_timing_ok = false
		var best_err := 1e9
		for df in [-1, 0, 1]:
			var st_c: float = clampf(sim_t + float(df) / hz, 0.0, 1.5)
			var wx: float = (40.0 + 240.0 * st_c) if st_c <= 1.0 else (280.0 - 160.0 * (st_c - 1.0))
			var e_c: float = maxf(absf(cur_p.x - wx), absf(cur_p.y - 60.0))
			if e_c < best_err:
				best_err = e_c
		if best_err > 1.0:
			_timing_ok = false
	for lm_t in [0.25, 0.5, 0.75, 1.0, 1.25, 1.5]:
		var lm_step = target_ticks if lm_t >= 1.5 else int(round(lm_t * hz))
		if _play_ticks == lm_step:
			if absf(cur_t - lm_t) > time_tol:
				_timing_ok = false
	if cur_t > 1e-4 and cur_t <= 2.0 + 1e-3:
		var t_pose: float = minf(cur_t, 1.5)
		var want_x: float = (40.0 + 240.0 * t_pose) if t_pose <= 1.0 else (280.0 - 160.0 * (t_pose - 1.0))
		var tick_err: float = maxf(absf(cur_p.x - want_x), absf(cur_p.y - 60.0))
		_max_err = maxf(_max_err, tick_err)
		_ticks += 1
	var max_wait_ticks: int = target_ticks + maxi(5, int(ceil(0.15 * hz)))
	if _play_ticks < max_wait_ticks and cur_t < 1.5 - 1e-4:
		return false
	var min_ticks: int = maxi(4, int(round(1.0 * hz)))
	var min_end_ticks: int = maxi(1, target_ticks - maxi(2, int(ceil(0.08 * hz))))
	var ok = (
		_ap.active
		and _speed_ok
		and _timing_ok
		and (cur_t >= 1.5 - 1e-4)
		and (_play_ticks >= min_end_ticks and _play_ticks <= max_wait_ticks)
		and (_ticks >= min_ticks)
		and (_max_err <= 0.5)
	)
	printerr("CUA_ANIM_END")
	print("ANIM_RT_OK:" + ("true" if ok else "false"))
	_done = true
	quit(0)
	return true

func _physics_process(_delta: float) -> bool:
	if _done:
		return true
	if _stage == 1 and _is_phys:
		return _step_auto_obs()
	return false

func _process(_delta: float) -> bool:
	if _done:
		return true
	if _stage == 0:
		_frames += 1
		if current_scene == null:
			if _frames < 10:
				return false
			print("ANIM_RT_OK:false")
			_done = true
			quit(0)
			return true
		if _frames < 2:
			return false
		var cap = current_scene.get_node_or_null("AnimPlayer")
		var cmv = current_scene.get_node_or_null("Mover")
		if (
			not (cap is AnimationPlayer and cmv is CanvasItem)
			or (not cap.active)
			or not cap.has_animation(_target_anim)
		):
			print("ANIM_RT_OK:false")
			_done = true
			quit(0)
			return true
		var pts = [[0.25, 100.0], [0.5, 160.0], [0.75, 220.0], [1.0, 280.0], [1.25, 240.0], [1.5, 200.0]]
		if _mode == "seek":
			cap.stop()
			cap.assigned_animation = _target_anim
			var all_seek := true
			for pt in pts:
				cap.seek(float(pt[0]), true)
				var sp: Vector2 = cmv.position
				if (
					not cap.active
					or absf(cap.current_animation_position - float(pt[0])) > 1e-3
					or absf(sp.x - float(pt[1])) > 0.2
					or absf(sp.y - 60.0) > 0.2
				):
					all_seek = false
					break
			printerr("CUA_ANIM_END")
			print("ANIM_RT_OK:" + ("true" if all_seek else "false"))
			_done = true
			quit(0)
			return true
		if _mode == "advance":
			var all_adv := (absf(cap.speed_scale - 1.0) <= 1e-4)
			cap.stop()
			cap.play(_target_anim)
			for pt in pts:
				cap.advance(0.25)
				var ap_p: Vector2 = cmv.position
				if (
					not cap.active
					or absf(cap.speed_scale - 1.0) > 1e-4
					or absf(cap.current_animation_position - float(pt[0])) > 1e-3
					or absf(ap_p.x - float(pt[1])) > 0.2
					or absf(ap_p.y - 60.0) > 0.2
				):
					all_adv = false
					break
			printerr("CUA_ANIM_END")
			print("ANIM_RT_OK:" + ("true" if all_adv else "false"))
			_done = true
			quit(0)
			return true
		if (
			(not cap.can_process())
			or int(cap.callback_mode_process) == 2
			or absf(cap.speed_scale - 1.0) > 1e-4
		):
			printerr("CUA_ANIM_END")
			print("ANIM_RT_OK:false")
			_done = true
			quit(0)
			return true
		_ap = cap
		_mv = cmv
		_is_phys = (int(_ap.callback_mode_process) == 0)
		_hz = float(Engine.physics_ticks_per_second) if _is_phys else 60.0
		if _hz < 4.0:
			printerr("CUA_ANIM_END")
			print("ANIM_RT_OK:false")
			_done = true
			quit(0)
			return true
		_ap.stop()
		_ap.play(_target_anim)
		_stage = 1
		_play_ticks = 0
		_wait_start_ticks = 0
		_idle_guard = 0
		return false
	if _is_phys:
		_idle_guard += 1
		if _idle_guard > 150:
			printerr("CUA_ANIM_END")
			print("ANIM_RT_OK:false")
			_done = true
			quit(0)
			return true
		return false
	return _step_auto_obs()
'''

_CUA_CHECK_RUNTIME_SIGNAL_GD = r'''extends Node

var _frames: int = 0
var _done: bool = false

func _ready() -> void:
	printerr("CUA_SIG_BEGIN")

func _process(_delta: float) -> void:
	if _done:
		return
	_frames += 1
	var tree = get_tree()
	if tree == null:
		return
	var cs = tree.current_scene
	if cs == null:
		if _frames < 15:
			return
		printerr("CUA_SIG_END")
		print("SIG_RUNTIME_OK:false")
		_done = true
		tree.quit(0)
		return
	if _frames < 2:
		return
	var ok := false
	var box = cs.get_node_or_null("Box")
	if box != null and box.has_signal("mouse_entered"):
		var conns = box.get_signal_connection_list("mouse_entered")
		if conns.size() == 1:
			var c = conns[0]
			var cb: Callable = c["callable"]
			var fl = int(c["flags"])
			if (
				not box.is_blocking_signals()
				and cb.is_valid()
				and cb.get_object() == cs
				and str(cb.get_method()) == "_on_box_mouse_entered"
				and cb.get_bound_arguments_count() == 0
				and cb.get_unbound_arguments_count() == 0
				and (fl == 2 or fl == 34)
			):
				var sig_arity_ok := false
				var cscr = cs.get_script()
				if cscr is Script:
					for m in cscr.get_script_method_list():
						if str(m.get("name", "")) == "_on_box_mouse_entered":
							var margs = m.get("args", [])
							var mdefs = m.get("default_args", [])
							if (margs.size() - mdefs.size()) <= 0:
								sig_arity_ok = true
							break
				if sig_arity_ok:
					box.mouse_entered.emit()
					ok = true
	printerr("CUA_SIG_END")
	print("SIG_RUNTIME_OK:" + ("true" if ok else "false"))
	_done = true
	tree.quit(0)
'''

_CUA_CHECK_SHADER_RT_GD = r'''extends SceneTree

var _frames: int = 0
var _stage: int = 0
var _done: bool = false
var _img_a: Image = null
var _saved_layers: int = 1

func _count_diff(a: Image, b: Image) -> Dictionary:
	if a == null or b == null:
		return {"changed": 0, "green": 0}
	var w: int = mini(a.get_width(), b.get_width())
	var h: int = mini(a.get_height(), b.get_height())
	var changed: int = 0
	var green: int = 0
	for y in range(h):
		for x in range(w):
			var c1 = a.get_pixel(x, y)
			var c2 = b.get_pixel(x, y)
			var d = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), absf(c1.b - c2.b))
			if d > 0.05:
				changed += 1
				if c1.g > c1.r + 0.15 and c1.g > c1.b + 0.15 and c1.g > 0.25:
					green += 1
	return {"changed": changed, "green": green}

func _sh_remap_list_active(val) -> bool:
	if not (val is PackedStringArray or val is Array):
		return false
	if val.size() == 0:
		return false
	var cur_loc = TranslationServer.get_locale()
	if cur_loc == "":
		cur_loc = "en"
	for entry_v in val:
		var entry = str(entry_v)
		var idx = entry.rfind(":")
		if idx <= 0:
			continue
		var tgt = entry.substr(0, idx)
		var loc = entry.substr(idx + 1)
		if tgt == "" or loc == "":
			continue
		if TranslationServer.compare_locales(cur_loc, loc) > 0 and FileAccess.file_exists(tgt):
			return true
	return false

func _has_sh_translation_remap(rp: String) -> bool:
	var trem = ProjectSettings.get_setting_with_override("internationalization/locale/translation_remaps")
	if not (trem is Dictionary):
		return false
	var norm_rp = rp.simplify_path()
	if trem.has(norm_rp) and _sh_remap_list_active(trem[norm_rp]):
		return true
	if norm_rp != rp and trem.has(rp) and _sh_remap_list_active(trem[rp]):
		return true
	return false

func _initialize() -> void:
	printerr("CUA_SH_BEGIN")
	var sc_res = OS.get_environment("CUA_SH_SCENE")
	if sc_res == "":
		printerr("CUA_SH_END")
		print("SHADER_RT_OK:false")
		_done = true
		quit(2)
		return
	var ps = ResourceLoader.load(sc_res, "PackedScene")
	if ps is PackedScene:
		var inst = ps.instantiate()
		if inst != null:
			root.add_child(inst)
			current_scene = inst
			return
	printerr("CUA_SH_END")
	print("SHADER_RT_OK:false")
	_done = true
	quit(0)

func _process(_delta: float) -> bool:
	if _done:
		return true
	_frames += 1
	if current_scene == null:
		if _frames < 10:
			return false
		print("SHADER_RT_OK:false")
		_done = true
		quit(0)
		return true
	var cs = current_scene
	var sb = cs.get_node_or_null("ShaderBox")
	if not (sb is MeshInstance3D):
		if _frames < 3:
			return false
		print("SHADER_RT_OK:false")
		_done = true
		quit(0)
		return true
	if _stage == 0:
		if _frames < 3:
			return false
		_img_a = root.get_texture().get_image()
		_saved_layers = sb.layers
		sb.layers = 0
		_stage = 1
		_frames = 0
		return false
	if _frames < 2:
		return false
	var img_b = root.get_texture().get_image()
	sb.layers = _saved_layers
	var diff = _count_diff(_img_a, img_b)
	var spx = int(diff["changed"])
	var gpx = int(diff["green"])
	var smat = sb.get_active_material(0) if (sb.mesh != null and sb.mesh.get_surface_count() > 0) else null
	var has_ov = (sb.material_overlay != null)
	var has_np = (smat != null and smat.next_pass != null)
	var sh_ok := false
	if smat is ShaderMaterial and smat.shader != null and smat.shader.resource_path != "":
		var rp = smat.shader.resource_path.simplify_path()
		var phys = FileAccess.get_file_as_string(rp) if FileAccess.file_exists(rp) else ""
		var target_ok := true
		if FileAccess.file_exists("res://_cua_target_shader.txt"):
			var want_src = FileAccess.get_file_as_string("res://_cua_target_shader.txt")
			if want_src != "" and smat.shader.code != want_src:
				target_ok = false
		sh_ok = (rp == "res://cube.gdshader") and (not FileAccess.file_exists(rp + ".remap")) and (not _has_sh_translation_remap(rp)) and (phys != "") and (smat.shader.code == phys) and target_ok
	var cam = root.get_camera_3d()
	var cam_ok = (cam != null) and ((cam.cull_mask & sb.layers) != 0)
	var ok = sh_ok and cam_ok and (not has_ov) and (not has_np) and (gpx >= 1000) and (gpx * 2 >= spx)
	printerr("CUA_SH_END")
	print("SHADER_RT_OK:" + ("true" if ok else "false"))
	_done = true
	quit(0)
	return true
'''

_CUA_CHECK_PCK_SCENE_GD = r'''extends SceneTree

var _want_title: String = ""
var _frames: int = 0
var _total_frames: int = 0
var _stage: int = 0
var _done: bool = false
var _img_full: Image = null
var _img_bg_black: Image = null
var _img_bg_white: Image = null
var _img_no_box: Image = null
var _img_t_black: Image = null
var _img_t_white: Image = null
var _img_no_title: Image = null
var _img_ref_tb: Image = null
var _img_ref_tw: Image = null
var _bg_probe: ColorRect = null
var _tbg_probe: ColorRect = null
var _ref_layer: CanvasLayer = null
var _ref_tbg_probe: ColorRect = null
var _had_t_sb_ov: bool = false
var _saved_t_sb: StyleBox = null
var _box_was_vis: bool = true
var _title_saved_vc: int = -1
var _title_saved_vr: float = 1.0

func _eff_alpha(ci: CanvasItem) -> float:
	var a: float = ci.self_modulate.a * ci.modulate.a
	if ci.top_level:
		return a
	var cur: Node = ci.get_parent()
	while cur != null:
		if cur is CanvasItem:
			a *= cur.modulate.a
			if cur.top_level:
				break
		cur = cur.get_parent()
	return a

func _visible_in_vp_mask(ci: CanvasItem, vp_cull: int) -> bool:
	var cur: Node = ci
	while cur != null:
		if cur is CanvasItem:
			if (cur.visibility_layer & vp_cull) == 0:
				return false
			if cur.top_level:
				break
		elif cur is CanvasLayer:
			if not cur.visible:
				return false
			break
		cur = cur.get_parent()
	return true

func _has_clip_children_on_chain(ci: CanvasItem) -> bool:
	var cur: Node = ci
	while cur != null:
		if cur is CanvasItem and int(cur.clip_children) != 0:
			return true
		if cur is CanvasItem and cur.top_level:
			break
		cur = cur.get_parent()
	return false

func _has_hidden_canvas_layer(ci: Node) -> bool:
	var cur: Node = ci.get_parent()
	while cur != null:
		if cur is CanvasLayer and not cur.visible:
			return true
		cur = cur.get_parent()
	return false

func _pck_has_active_otxf(ctrl: Control) -> bool:
	var cur: Node = ctrl
	while cur != null:
		if cur is Control:
			var en_v = cur.get("offset_transform_enabled")
			if en_v is bool and en_v:
				var op = cur.get("offset_transform_position")
				var opr = cur.get("offset_transform_position_ratio")
				var osc = cur.get("offset_transform_scale")
				var orot = cur.get("offset_transform_rotation")
				var op_v: Vector2 = op if op is Vector2 else Vector2.ZERO
				var opr_v: Vector2 = opr if opr is Vector2 else Vector2.ZERO
				var osc_v: Vector2 = osc if osc is Vector2 else Vector2.ONE
				var orot_v: float = float(orot) if (orot is float or orot is int) else 0.0
				if (
					op_v.distance_to(Vector2.ZERO) > 1e-4
					or opr_v.distance_to(Vector2.ZERO) > 1e-4
					or osc_v.distance_to(Vector2.ONE) > 1e-4
					or absf(orot_v) > 1e-4
				):
					return true
		if cur is CanvasItem and cur.top_level:
			break
		cur = cur.get_parent()
	return false

func _pck_font_glyph_ok(lbl: Label) -> bool:
	var fnt: Font = lbl.label_settings.font if (lbl.label_settings != null and lbl.label_settings.font != null) else lbl.get_theme_font("font")
	var fsz: int = lbl.label_settings.font_size if lbl.label_settings != null else lbl.get_theme_font_size("font_size")
	if fnt == null or fsz < 4:
		return false
	var cur_f: Font = fnt
	var depth := 0
	while cur_f is FontVariation and depth < 16:
		var fv: FontVariation = cur_f
		var vt: Transform2D = fv.variation_transform
		var lx: float = vt.x.length()
		var ly: float = vt.y.length()
		if (
			vt.determinant() <= 1e-3
			or vt.x.x < 0.5
			or vt.y.y < 0.5
			or lx < 0.5
			or ly < 0.5
			or absf(vt.x.y) > 0.15 * lx
			or absf(vt.y.x) > 0.15 * ly
			or maxf(lx / ly, ly / lx) > 2.0
			or absf(fv.variation_embolden) > 0.5
			or fv.spacing_glyph < -2
		):
			return false
		cur_f = fv.base_font
		depth += 1
	return true

func _diff_stats(img_a: Image, img_b: Image) -> Dictionary:
	if img_a == null or img_b == null:
		return {"changed": 0, "w": 0, "h": 0}
	var w: int = mini(img_a.get_width(), img_b.get_width())
	var h: int = mini(img_a.get_height(), img_b.get_height())
	var changed: int = 0
	var min_x: int = w
	var max_x: int = -1
	var min_y: int = h
	var max_y: int = -1
	for y in range(h):
		for x in range(w):
			var c1 = img_a.get_pixel(x, y)
			var c2 = img_b.get_pixel(x, y)
			var d = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), absf(c1.b - c2.b))
			if d > 0.05:
				changed += 1
				if x < min_x: min_x = x
				if x > max_x: max_x = x
				if y < min_y: min_y = y
				if y > max_y: max_y = y
	var bw = (max_x - min_x + 1) if max_x >= min_x else 0
	var bh = (max_y - min_y + 1) if max_y >= min_y else 0
	return {"changed": changed, "w": bw, "h": bh}

func _diff_stats_in_rect(img_a: Image, img_b: Image, rect: Rect2, pad: float = 4.0) -> Dictionary:
	if img_a == null or img_b == null:
		return {"changed": 0, "outside": 0, "w": 0, "h": 0, "min_x": -1, "max_x": -1}
	var w: int = mini(img_a.get_width(), img_b.get_width())
	var h: int = mini(img_a.get_height(), img_b.get_height())
	var grown: Rect2 = rect.grow(pad)
	var changed: int = 0
	var outside: int = 0
	var min_x: int = w
	var max_x: int = -1
	var min_y: int = h
	var max_y: int = -1
	for y in range(h):
		for x in range(w):
			var c1 = img_a.get_pixel(x, y)
			var c2 = img_b.get_pixel(x, y)
			var d = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), absf(c1.b - c2.b))
			if d > 0.05:
				if grown.has_point(Vector2(float(x), float(y))):
					changed += 1
					if x < min_x: min_x = x
					if x > max_x: max_x = x
					if y < min_y: min_y = y
					if y > max_y: max_y = y
				else:
					outside += 1
	var bw = (max_x - min_x + 1) if max_x >= min_x else 0
	var bh = (max_y - min_y + 1) if max_y >= min_y else 0
	return {
		"changed": changed,
		"outside": outside,
		"w": bw,
		"h": bh,
		"min_x": min_x if max_x >= min_x else -1,
		"max_x": max_x,
	}

func _compare_title_alpha_masks(
	img_tb: Image,
	img_tw: Image,
	img_ref_tb: Image,
	img_ref_tw: Image,
	img_full: Image,
	img_no_title: Image,
	rect: Rect2
) -> Dictionary:
	if img_tb == null or img_tw == null or img_ref_tb == null or img_ref_tw == null or img_full == null or img_no_title == null:
		return {
			"ref_core": 0,
			"act_core_match": 0,
			"iou": 0.0,
			"all_bands_ok": false,
			"band_count": 0,
			"ref_w": 0,
			"ref_h": 0,
			"ref_min_x": -1,
			"ref_max_x": -1,
			"act_min_x": -1,
			"act_max_x": -1,
		}
	var w: int = mini(mini(img_tb.get_width(), img_tw.get_width()), mini(img_ref_tb.get_width(), img_ref_tw.get_width()))
	var h: int = mini(mini(img_tb.get_height(), img_tw.get_height()), mini(img_ref_tb.get_height(), img_ref_tw.get_height()))
	var x0: int = clampi(int(ceil(rect.position.x)), 0, w)
	var x1: int = clampi(int(floor(rect.end.x)), 0, w)
	var y0: int = clampi(int(ceil(rect.position.y)), 0, h)
	var y1: int = clampi(int(floor(rect.end.y)), 0, h)
	var ref_core: int = 0
	var act_core_match: int = 0
	var inter: int = 0
	var uni: int = 0
	var rmin_x: int = w
	var rmax_x: int = -1
	var rmin_y: int = h
	var rmax_y: int = -1
	var amin_x: int = w
	var amax_x: int = -1
	var col_w: int = maxi(0, x1 - x0)
	var col_ref_vis: PackedInt32Array = PackedInt32Array()
	var col_ref_core: PackedInt32Array = PackedInt32Array()
	var col_act_core: PackedInt32Array = PackedInt32Array()
	var col_inter: PackedInt32Array = PackedInt32Array()
	var col_uni: PackedInt32Array = PackedInt32Array()
	var col_scene_vis: PackedInt32Array = PackedInt32Array()
	col_ref_vis.resize(col_w)
	col_ref_core.resize(col_w)
	col_act_core.resize(col_w)
	col_inter.resize(col_w)
	col_uni.resize(col_w)
	col_scene_vis.resize(col_w)
	for y in range(y0, y1):
		for x in range(x0, x1):
			var ci = x - x0
			var rcb = img_ref_tb.get_pixel(x, y)
			var rcw = img_ref_tw.get_pixel(x, y)
			var rbl = maxf(maxf(absf(rcw.r - rcb.r), absf(rcw.g - rcb.g)), absf(rcw.b - rcb.b))
			var acb = img_tb.get_pixel(x, y)
			var acw = img_tw.get_pixel(x, y)
			var abl = maxf(maxf(absf(acw.r - acb.r), absf(acw.g - acb.g)), absf(acw.b - acb.b))
			if rbl <= 0.02:
				ref_core += 1
				col_ref_core[ci] += 1
				if abl <= 0.02:
					act_core_match += 1
					col_act_core[ci] += 1
			var mr = (rbl <= 0.50)
			var ma = (abl <= 0.50)
			if mr:
				col_ref_vis[ci] += 1
				if x < rmin_x: rmin_x = x
				if x > rmax_x: rmax_x = x
				if y < rmin_y: rmin_y = y
				if y > rmax_y: rmax_y = y
				var cf = img_full.get_pixel(x, y)
				var cn = img_no_title.get_pixel(x, y)
				if maxf(maxf(absf(cf.r - cn.r), absf(cf.g - cn.g)), absf(cf.b - cn.b)) > 0.05:
					col_scene_vis[ci] += 1
			if ma:
				if x < amin_x: amin_x = x
				if x > amax_x: amax_x = x
			if mr or ma:
				uni += 1
				col_uni[ci] += 1
				if mr and ma:
					inter += 1
					col_inter[ci] += 1
	# Verify every contiguous horizontal non-space glyph band independently (catches even an absent/faded hyphen)
	var all_bands_ok := true
	var band_count := 0
	var bi := 0
	while bi < col_w:
		if col_ref_vis[bi] == 0:
			bi += 1
			continue
		var bj := bi
		var b_rvis := 0
		var b_rcore := 0
		var b_acore := 0
		var b_inter := 0
		var b_uni := 0
		var b_svis := 0
		while bj < col_w and col_ref_vis[bj] > 0:
			b_rvis += col_ref_vis[bj]
			b_rcore += col_ref_core[bj]
			b_acore += col_act_core[bj]
			b_inter += col_inter[bj]
			b_uni += col_uni[bj]
			b_svis += col_scene_vis[bj]
			bj += 1
		band_count += 1
		if b_rcore > 0 and float(b_acore) < 0.90 * float(b_rcore):
			all_bands_ok = false
		if b_uni > 0 and float(b_inter) < 0.70 * float(b_uni):
			all_bands_ok = false
		if b_rvis > 0 and float(b_svis) < 0.50 * float(b_rvis):
			all_bands_ok = false
		bi = bj
	if band_count == 0:
		all_bands_ok = false
	return {
		"ref_core": ref_core,
		"act_core_match": act_core_match,
		"iou": (float(inter) / float(uni)) if uni > 0 else 0.0,
		"all_bands_ok": all_bands_ok,
		"band_count": band_count,
		"ref_w": (rmax_x - rmin_x + 1) if rmax_x >= rmin_x else 0,
		"ref_h": (rmax_y - rmin_y + 1) if rmax_y >= rmin_y else 0,
		"ref_min_x": rmin_x if rmax_x >= rmin_x else -1,
		"ref_max_x": rmax_x,
		"act_min_x": amin_x if amax_x >= amin_x else -1,
		"act_max_x": amax_x,
	}

func _make_matching_empty_stylebox(lbl: Label) -> StyleBoxEmpty:
	var sb = StyleBoxEmpty.new()
	var orig = lbl.get_theme_stylebox("normal")
	if orig != null:
		sb.content_margin_left = orig.get_margin(SIDE_LEFT)
		sb.content_margin_top = orig.get_margin(SIDE_TOP)
		sb.content_margin_right = orig.get_margin(SIDE_RIGHT)
		sb.content_margin_bottom = orig.get_margin(SIDE_BOTTOM)
	return sb

func _freeze_subtree(n: Node) -> void:
	n.process_mode = Node.PROCESS_MODE_DISABLED
	for c in n.get_children():
		_freeze_subtree(c)

func _initialize() -> void:
	_want_title = OS.get_environment("CUA_WANT_TITLE")
	if _want_title == "":
		print("PCK_SCENE_OK:false")
		_done = true
		quit(2)
		return
	var ms = ProjectSettings.get_setting_with_override("application/run/main_scene")
	var resolved := ""
	if ms is String or ms is StringName:
		resolved = str(ms)
	if resolved.begins_with("uid://"):
		var uid_id = ResourceUID.text_to_id(resolved)
		if uid_id != ResourceUID.INVALID_ID and ResourceUID.has_id(uid_id):
			resolved = ResourceUID.get_id_path(uid_id)
		else:
			resolved = ""
	elif resolved != "" and (not resolved.begins_with("res://")) and (not resolved.begins_with("user://")) and (not resolved.begins_with("/")):
		resolved = "res://" + resolved
	if resolved.begins_with("res://") and ResourceLoader.exists(resolved):
		var ps = ResourceLoader.load(resolved, "PackedScene")
		if ps is PackedScene:
			var inst = ps.instantiate()
			if inst != null:
				root.add_child(inst)
				current_scene = inst
				return
	print("PCK_SCENE_OK:false")
	_done = true
	quit(0)

func _box_exact_coverage(
	img_blk: Image,
	img_wht: Image,
	img_full: Image,
	img_no_box: Image,
	box_size: Vector2,
	b_img_xf: Transform2D,
	box_img_rect: Rect2
) -> Dictionary:
	if img_blk == null or img_wht == null or img_full == null or img_no_box == null:
		return {"max_bleed": 1.0, "total": 0, "vis_cov": 0}
	if absf(b_img_xf.determinant()) <= 1e-6:
		return {"max_bleed": 1.0, "total": 0, "vis_cov": 0}
	var inv_xf: Transform2D = b_img_xf.affine_inverse()
	var w: int = mini(mini(img_blk.get_width(), img_wht.get_width()), mini(img_full.get_width(), img_no_box.get_width()))
	var h: int = mini(mini(img_blk.get_height(), img_wht.get_height()), mini(img_full.get_height(), img_no_box.get_height()))
	var x0: int = clampi(int(floor(box_img_rect.position.x)), 0, w)
	var x1: int = clampi(int(ceil(box_img_rect.end.x)), 0, w)
	var y0: int = clampi(int(floor(box_img_rect.position.y)), 0, h)
	var y1: int = clampi(int(ceil(box_img_rect.end.y)), 0, h)
	var max_bleed: float = 0.0
	var total: int = 0
	var vis_cov: int = 0
	for y in range(y0, y1):
		for x in range(x0, x1):
			var lp: Vector2 = inv_xf * Vector2(float(x) + 0.5, float(y) + 0.5)
			if lp.x >= 0.49 and lp.x <= box_size.x - 0.49 and lp.y >= 0.49 and lp.y <= box_size.y - 0.49:
				total += 1
				var cb = img_blk.get_pixel(x, y)
				var cw = img_wht.get_pixel(x, y)
				var bl = maxf(maxf(absf(cw.r - cb.r), absf(cw.g - cb.g)), absf(cw.b - cb.b))
				if bl > max_bleed:
					max_bleed = bl
				var cf = img_full.get_pixel(x, y)
				var cn = img_no_box.get_pixel(x, y)
				if maxf(maxf(absf(cf.r - cn.r), absf(cf.g - cn.g)), absf(cf.b - cn.b)) > 0.05:
					vis_cov += 1
	return {"max_bleed": max_bleed if total > 0 else 1.0, "total": total, "vis_cov": vis_cov}

func _process(_delta: float) -> bool:
	if _done:
		return true
	_total_frames += 1
	_frames += 1
	if current_scene == null:
		if _total_frames < 30:
			return false
		print("PCK_SCENE_OK:false")
		_done = true
		quit(0)
		return true
	var cs = current_scene
	var box = cs.get_node_or_null("Box")
	var title = cs.get_node_or_null("Title")
	if not (box is ColorRect and title is Label):
		if _total_frames < 30:
			return false
		print("PCK_SCENE_OK:false")
		_done = true
		quit(0)
		return true
	if _stage == 0:
		if _total_frames < 18:
			return false
		paused = true
		for sname in ["process_frame", "physics_frame"]:
			for conn in get_signal_connection_list(sname):
				var cb: Callable = conn["callable"]
				if is_connected(sname, cb):
					disconnect(sname, cb)
		for rch in root.get_children():
			_freeze_subtree(rch)
		_img_full = root.get_texture().get_image()
		_bg_probe = ColorRect.new()
		_bg_probe.show_behind_parent = true
		_bg_probe.position = Vector2.ZERO
		_bg_probe.size = box.size
		_bg_probe.color = Color(0, 0, 0, 1)
		box.add_child(_bg_probe)
		_stage = 1
		_frames = 0
		return false
	if _stage == 1:
		if _frames < 2:
			return false
		_img_bg_black = root.get_texture().get_image()
		_bg_probe.color = Color(1, 1, 1, 1)
		_stage = 2
		_frames = 0
		return false
	if _stage == 2:
		if _frames < 2:
			return false
		_img_bg_white = root.get_texture().get_image()
		box.remove_child(_bg_probe)
		_bg_probe.free()
		_bg_probe = null
		_box_was_vis = box.visible
		box.visible = false
		_stage = 3
		_frames = 0
		return false
	if _stage == 3:
		if _frames < 2:
			return false
		_img_no_box = root.get_texture().get_image()
		box.visible = _box_was_vis
		_had_t_sb_ov = title.has_theme_stylebox_override("normal")
		_saved_t_sb = title.get_theme_stylebox("normal") if _had_t_sb_ov else null
		title.add_theme_stylebox_override("normal", _make_matching_empty_stylebox(title))
		_tbg_probe = ColorRect.new()
		_tbg_probe.show_behind_parent = true
		_tbg_probe.position = Vector2.ZERO
		_tbg_probe.size = title.size
		_tbg_probe.color = Color(0, 0, 0, 1)
		title.add_child(_tbg_probe)
		_stage = 4
		_frames = 0
		return false
	if _stage == 4:
		if _frames < 2:
			return false
		_img_t_black = root.get_texture().get_image()
		_tbg_probe.color = Color(1, 1, 1, 1)
		_stage = 5
		_frames = 0
		return false
	if _stage == 5:
		if _frames < 2:
			return false
		_img_t_white = root.get_texture().get_image()
		title.remove_child(_tbg_probe)
		_tbg_probe.free()
		_tbg_probe = null
		if _had_t_sb_ov:
			title.add_theme_stylebox_override("normal", _saved_t_sb)
		else:
			title.remove_theme_stylebox_override("normal")
		_title_saved_vc = title.visible_characters
		_title_saved_vr = title.visible_ratio
		title.visible_ratio = 0.0
		_stage = 6
		_frames = 0
		return false
	if _stage == 6:
		if _frames < 2:
			return false
		_img_no_title = root.get_texture().get_image()
		var wrap = Node2D.new()
		wrap.transform = title.get_global_transform_with_canvas()
		wrap.z_index = 4096
		var rlbl = Label.new()
		rlbl.auto_translate_mode = Node.AUTO_TRANSLATE_MODE_DISABLED
		rlbl.text = title.text
		rlbl.uppercase = title.uppercase
		rlbl.horizontal_alignment = title.horizontal_alignment
		rlbl.vertical_alignment = title.vertical_alignment
		rlbl.autowrap_mode = title.autowrap_mode
		rlbl.position = Vector2.ZERO
		rlbl.size = title.size
		rlbl.add_theme_stylebox_override("normal", _make_matching_empty_stylebox(title))
		var rfnt: Font = title.label_settings.font if (title.label_settings != null and title.label_settings.font != null) else title.get_theme_font("font")
		var rfsz: int = title.label_settings.font_size if title.label_settings != null else title.get_theme_font_size("font_size")
		var rfc: Color = title.label_settings.font_color if title.label_settings != null else title.get_theme_color("font_color")
		if rfnt != null:
			rlbl.add_theme_font_override("font", rfnt)
		rlbl.add_theme_font_size_override("font_size", rfsz)
		rlbl.add_theme_color_override("font_color", Color(rfc.r, rfc.g, rfc.b, 1.0))
		var rtbg = ColorRect.new()
		rtbg.show_behind_parent = true
		rtbg.position = Vector2.ZERO
		rtbg.size = title.size
		rtbg.color = Color(0, 0, 0, 1)
		rlbl.add_child(rtbg)
		wrap.add_child(rlbl)
		var rlay = CanvasLayer.new()
		rlay.layer = 128
		rlay.add_child(wrap)
		_ref_layer = rlay
		_ref_tbg_probe = rtbg
		root.add_child(rlay)
		_stage = 7
		_frames = 0
		return false
	if _stage == 7:
		if _frames < 2:
			return false
		_img_ref_tb = root.get_texture().get_image()
		_ref_tbg_probe.color = Color(1, 1, 1, 1)
		_stage = 8
		_frames = 0
		return false
	if _stage == 8:
		if _frames < 2:
			return false
		_img_ref_tw = root.get_texture().get_image()
		if _ref_layer != null:
			root.remove_child(_ref_layer)
			_ref_layer.free()
			_ref_layer = null
			_ref_tbg_probe = null
		_stage = 9
	var img_no_title = _img_no_title
	title.visible_ratio = _title_saved_vr
	title.visible_characters = _title_saved_vc
	var ok := false
	var vp_node: Viewport = cs.get_viewport()
	var vp_cull: int = vp_node.canvas_cull_mask if vp_node != null else 0xffffffff
	var box_a = _eff_alpha(box) * box.color.a
	var fa: float = title.get_theme_color("font_color").a
	if title.label_settings != null:
		fa = title.label_settings.font_color.a
	var title_a = _eff_alpha(title) * fa
	var vp_vis_rect: Rect2 = vp_node.get_visible_rect() if vp_node != null else Rect2()
	var bxf: Transform2D = box.get_global_transform_with_canvas()
	var brect := Rect2(bxf * Vector2.ZERO, Vector2.ZERO).expand(bxf * Vector2(box.size.x, 0.0)).expand(bxf * Vector2(0.0, box.size.y)).expand(bxf * box.size)
	var txf: Transform2D = title.get_global_transform_with_canvas()
	var trect := Rect2(txf * Vector2.ZERO, Vector2.ZERO).expand(txf * Vector2(title.size.x, 0.0)).expand(txf * Vector2(0.0, title.size.y)).expand(txf * title.size)
	var box_geom_ok = absf(bxf.determinant()) > 1e-4 and brect.size.x >= 1.0 and brect.size.y >= 1.0 and (not _pck_has_active_otxf(box))
	var title_geom_ok = absf(txf.determinant()) > 1e-4 and trect.size.x >= 1.0 and trect.size.y >= 1.0 and (not _pck_has_active_otxf(title))
	var vp_tol_rect := vp_vis_rect.grow(0.01)
	var box_in_vp = vp_vis_rect.size.x > 0.0 and vp_vis_rect.size.y > 0.0 and vp_tol_rect.encloses(brect)
	var title_in_vp = vp_vis_rect.size.x > 0.0 and vp_vis_rect.size.y > 0.0 and vp_tol_rect.encloses(trect)
	var title_chars_ok = (title.visible_characters == -1 or title.visible_characters >= title.text.length()) and title.visible_ratio >= 1.0 and title.lines_skipped == 0 and title.get_visible_line_count() >= 1 and _pck_font_glyph_ok(title)
	var title_unclipped = (not title.clip_text) and (int(title.text_overrun_behavior) == 0)
	if not title_unclipped:
		var fnt = title.label_settings.font if (title.label_settings != null and title.label_settings.font != null) else title.get_theme_font("font")
		var fsz = title.label_settings.font_size if title.label_settings != null else title.get_theme_font_size("font_size")
		var disp_txt = title.text.to_upper() if title.uppercase else title.text
		var lsb = title.get_theme_stylebox("normal")
		var pad_x = (lsb.get_margin(SIDE_LEFT) + lsb.get_margin(SIDE_RIGHT)) if lsb != null else 0.0
		var pad_y = (lsb.get_margin(SIDE_TOP) + lsb.get_margin(SIDE_BOTTOM)) if lsb != null else 0.0
		var avail_w = maxf(0.0, title.size.x - pad_x)
		var avail_h = maxf(0.0, title.size.y - pad_y)
		if fnt != null:
			var str_sz = fnt.get_string_size(disp_txt, HORIZONTAL_ALIGNMENT_LEFT, -1, fsz)
			title_unclipped = (avail_w + 1.0 >= str_sz.x and avail_h + 1.0 >= str_sz.y)
	# Ground-truth rendered pixel verification in the actual OpenGL3 framebuffer + window bounds + opacity
	var render_ok := false
	if _img_full != null and _img_no_box != null and img_no_title != null and _img_bg_black != null and _img_bg_white != null and vp_vis_rect.size.x > 0.0 and vp_vis_rect.size.y > 0.0:
		var img_w = float(_img_full.get_width())
		var img_h = float(_img_full.get_height())
		var win_w = float(root.size.x)
		var win_h = float(root.size.y)
		var final_xf: Transform2D = root.get_final_transform()
		var bs_xf: Transform2D = final_xf * bxf
		var bs_rect := Rect2(bs_xf * Vector2.ZERO, Vector2.ZERO).expand(bs_xf * Vector2(box.size.x, 0.0)).expand(bs_xf * Vector2(0.0, box.size.y)).expand(bs_xf * box.size)
		var ts_xf: Transform2D = final_xf * txf
		var ts_rect := Rect2(ts_xf * Vector2.ZERO, Vector2.ZERO).expand(ts_xf * Vector2(title.size.x, 0.0)).expand(ts_xf * Vector2(0.0, title.size.y)).expand(ts_xf * title.size)
		var win_rect := Rect2(-0.01, -0.01, win_w + 0.02, win_h + 0.02)
		var img_sx = img_w / vp_vis_rect.size.x
		var img_sy = img_h / vp_vis_rect.size.y
		var exp_bw = brect.size.x * img_sx
		var exp_bh = brect.size.y * img_sy
		var box_img_rect := Rect2(
			(brect.position.x - vp_vis_rect.position.x) * img_sx,
			(brect.position.y - vp_vis_rect.position.y) * img_sy,
			exp_bw,
			exp_bh
		)
		var bstats = _diff_stats_in_rect(_img_full, _img_no_box, box_img_rect, 4.0)
		var vp_to_img := Transform2D(Vector2(img_sx, 0.0), Vector2(0.0, img_sy), Vector2(-vp_vis_rect.position.x * img_sx, -vp_vis_rect.position.y * img_sy))
		var b_img_xf: Transform2D = vp_to_img * bxf
		var bcov = _box_exact_coverage(_img_bg_black, _img_bg_white, _img_full, _img_no_box, box.size, b_img_xf, box_img_rect)
		var title_img_rect := Rect2(
			(trect.position.x - vp_vis_rect.position.x) * img_sx,
			(trect.position.y - vp_vis_rect.position.y) * img_sy,
			trect.size.x * img_sx,
			trect.size.y * img_sy
		)
		var tstats = _diff_stats_in_rect(_img_full, img_no_title, title_img_rect, 4.0)
		var bg_bleed = float(bcov["max_bleed"])
		var amask = _compare_title_alpha_masks(_img_t_black, _img_t_white, _img_ref_tb, _img_ref_tw, _img_full, img_no_title, title_img_rect)
		var box_px_ok = (
			img_w >= 1.0 and img_h >= 1.0
			and win_w >= 1.0 and win_h >= 1.0
			and win_rect.encloses(bs_rect)
			and bg_bleed <= 0.015
			and int(bcov["total"]) >= 80
			and float(bcov["vis_cov"]) >= 0.90 * float(bcov["total"])
			and float(bstats["changed"]) >= maxf(80.0, 0.70 * exp_bw * exp_bh)
			and float(bstats["w"]) >= maxf(4.0, 0.95 * exp_bw)
			and float(bstats["h"]) >= maxf(4.0, 0.95 * exp_bh)
		)
		var fnt_m = title.label_settings.font if (title.label_settings != null and title.label_settings.font != null) else title.get_theme_font("font")
		var fsz_m = title.label_settings.font_size if title.label_settings != null else title.get_theme_font_size("font_size")
		var disp_m = title.text.to_upper() if title.uppercase else title.text
		var str_sz_m = fnt_m.get_string_size(disp_m, HORIZONTAL_ALIGNMENT_LEFT, -1, fsz_m) if fnt_m != null else Vector2(56.0, 16.0)
		var min_t_px = int(maxf(40.0, 120.0 * img_sx * img_sy))
		var min_t_w = int(maxf(maxf(12.0, 40.0 * img_sx), 0.70 * str_sz_m.x * img_sx))
		var min_t_h = int(maxf(maxf(4.0, 8.0 * img_sy), 0.40 * str_sz_m.y * img_sy))
		var ref_core_n: int = int(amask["ref_core"])
		var act_core_n: int = int(amask["act_core_match"])
		var core_ratio: float = (float(act_core_n) / float(ref_core_n)) if ref_core_n > 0 else 0.0
		var ref_mw: int = int(amask["ref_w"])
		var ref_mh: int = int(amask["ref_h"])
		var rmin_x: int = int(amask["ref_min_x"])
		var rmax_x: int = int(amask["ref_max_x"])
		var amin_x: int = int(amask["act_min_x"])
		var amax_x: int = int(amask["act_max_x"])
		var vmin_x: int = int(tstats["min_x"])
		var vmax_x: int = int(tstats["max_x"])
		var mask_full_ok = (
			ref_core_n >= 15
			and core_ratio >= 0.95
			and bool(amask["all_bands_ok"])
			and float(amask["iou"]) >= 0.75
			and rmin_x >= 0 and amin_x >= 0
			and abs(amin_x - rmin_x) <= 2
			and abs(amax_x - rmax_x) <= 2
			and vmin_x >= 0
			and abs(vmin_x - rmin_x) <= 3
			and abs(vmax_x - rmax_x) <= 3
			and int(tstats["w"]) >= int(0.85 * float(ref_mw))
			and int(tstats["h"]) >= int(0.75 * float(ref_mh))
		)
		var title_px_ok = (
			win_rect.encloses(ts_rect)
			and int(tstats["changed"]) >= min_t_px
			and int(tstats["w"]) >= min_t_w
			and int(tstats["h"]) >= min_t_h
			and mask_full_ok
		)
		render_ok = box_px_ok and title_px_ok
	if (
		box.is_visible_in_tree()
		and not _has_hidden_canvas_layer(box)
		and _visible_in_vp_mask(box, vp_cull)
		and not _has_clip_children_on_chain(box)
		and box_a >= 0.99
		and box.size.x > 0.0
		and box.size.y > 0.0
		and box_geom_ok
		and box_in_vp
		and title.is_visible_in_tree()
		and not _has_hidden_canvas_layer(title)
		and _visible_in_vp_mask(title, vp_cull)
		and not _has_clip_children_on_chain(title)
		and title_a >= 0.99
		and title_chars_ok
		and title_unclipped
		and title_geom_ok
		and title_in_vp
		and render_ok
		and title.text == _want_title
	):
		ok = true
	print("PCK_SCENE_OK:" + ("true" if ok else "false"))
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


def _fmt_exact_double(v: object) -> str:
    if isinstance(v, str):
        return v
    if not isinstance(v, (int, float)):
        return str(v)
    fv = float(v)
    if math.isnan(fv) or math.isinf(fv):
        return str(fv)
    if fv == 0.0:
        return "0"
    if fv == int(fv) and abs(fv) < 1e15:
        return str(int(fv))
    return f"{fv:.12g}"


def _check_file_exists(root: Path, rel: str) -> bool | None:
    """Safely check whether rel exists under root without following symlinks (None if invalid path)."""
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return None
    parts = Path(rel).parts
    if not parts:
        return None
    dir_fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        os.lstat(parts[-1], dir_fd=dir_fd)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False
    finally:
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _read_bytes_safe(root: Path, rel: str, *, max_bytes: int = MAX_BYTES) -> tuple[bytes | None, str | None]:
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
        if st.st_size > max_bytes:
            return None, "file too large"
        chunks: list[bytes] = []
        total = 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            total += len(b)
            if total > max_bytes:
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


def _strip_gd_comments_and_triples(gd_txt: str) -> list[tuple[bool, str]]:
    """Strip triple-quoted strings and '#' comments line-by-line BEFORE joining backslash continuations."""
    gd_txt = gd_txt.removeprefix("\ufeff")
    out: list[tuple[bool, str]] = []
    in_triple: str | None = None
    for raw_line in gd_txt.splitlines():
        line = raw_line
        if in_triple is not None:
            end_i = line.find(in_triple)
            if end_i == -1:
                continue
            line = line[end_i + 3 :]
            in_triple = None
        is_indented = bool(raw_line) and raw_line[0].isspace()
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
        out.append((is_indented, "".join(out_chars)))
    # Now join logical lines ending with an unquoted backslash (comments already stripped!)
    joined: list[tuple[bool, str]] = []
    idx = 0
    while idx < len(out):
        ind, txt = out[idx]
        cur = txt.rstrip(" \t\r")
        while cur.endswith("\\") and idx + 1 < len(out):
            idx += 1
            cur = cur[:-1] + " " + out[idx][1].lstrip(" \t")
            cur = cur.rstrip(" \t\r")
        joined.append((ind, cur))
        idx += 1
    return joined


def _is_gd_ident_start(ch: str) -> bool:
    return ch == "_" or ch in "\u1885\u1886\u2118\u212e\u309b\u309c" or unicodedata.category(ch) in (
        "Lu",
        "Ll",
        "Lt",
        "Lm",
        "Lo",
        "Nl",
    )


def _is_gd_ident_cont(ch: str) -> bool:
    return _is_gd_ident_start(ch) or unicodedata.category(ch) in ("Nd", "Mn", "Mc", "Pc", "Cf")


def _read_gd_ident(s: str, pos: int, *, allow_dot: bool = False) -> tuple[str, int]:
    n = len(s)
    if pos >= n or not _is_gd_ident_start(s[pos]):
        return "", pos
    i = pos + 1
    while i < n and (_is_gd_ident_cont(s[i]) or (allow_dot and s[i] == ".")):
        i += 1
    return s[pos:i], i


def _extract_gd_base(gd_txt: str) -> str:
    """Extract outer (column-0 unindented) GDScript `extends <Base>`, supporting Unicode combining marks, UAX#31 Other_ID_Start, tabs, semicolons, annotations, and class_name."""
    for is_indented, line in _strip_gd_comments_and_triples(gd_txt):
        if is_indented:
            continue
        cleaned = line.strip()
        if not cleaned:
            continue
        rest = cleaned
        while True:
            while rest.startswith("@"):
                ann_name, end_i = _read_gd_ident(rest, 1)
                if not ann_name:
                    break
                j = end_i
                while j < len(rest) and rest[j] in " \t":
                    j += 1
                if j < len(rest) and rest[j] == "(":
                    depth = 1
                    j += 1
                    while j < len(rest) and depth > 0:
                        if rest[j] == "(":
                            depth += 1
                        elif rest[j] == ")":
                            depth -= 1
                        j += 1
                rest = rest[j:].lstrip(" \t;")
            if rest.startswith("class_name") and len(rest) > 10 and rest[10] in " \t":
                cn_rest = rest[10:].lstrip(" \t")
                cn_tok, cn_end = _read_gd_ident(cn_rest, 0)
                if cn_tok:
                    rest = cn_rest[cn_end:].lstrip(" \t;")
                    continue
            break
        if rest.startswith("extends") and len(rest) > 7 and rest[7] in " \t":
            ex_rest = rest[7:].lstrip(" \t")
            if ex_rest.startswith(('"', "'")):
                q = ex_rest[0]
                end_q = ex_rest.find(q, 1)
                if end_q > 1:
                    return ex_rest[1:end_q]
            tok, _ = _read_gd_ident(ex_rest, 0, allow_dot=True)
            if tok:
                return tok
    return "RefCounted"


def _write_global_class_cache(proj: Path) -> None:
    """Statically build or augment .godot/global_script_class_cache.cfg from copied .gd files without overwriting valid existing entries."""
    cache_path = proj / ".godot" / "global_script_class_cache.cfg"
    existing_blocks: list[str] = []
    existing_paths: set[str] = set()
    if cache_path.is_file() and not cache_path.is_symlink():
        try:
            raw_cache = cache_path.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"\{[^{}]*\}", raw_cache):
                blk = m.group(0)
                pm = re.search(r'"path"\s*:\s*"(res://[^"]+)"', blk)
                if pm:
                    rel_f = pm.group(1).removeprefix("res://")
                    cand = proj / rel_f
                    if cand.is_file() and not cand.is_symlink():
                        existing_blocks.append(blk)
                        existing_paths.add(pm.group(1))
        except OSError:
            pass
    entries: list[str] = list(existing_blocks)
    for gd_path in sorted(proj.rglob("*.gd")):
        if gd_path.is_symlink() or not gd_path.is_file():
            continue
        if ".godot" in gd_path.relative_to(proj).parts:
            continue
        res_path = "res://" + gd_path.relative_to(proj).as_posix()
        if res_path in existing_paths:
            continue
        try:
            txt = gd_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cls_name: str | None = None
        is_tool = False
        for is_indented, line in _strip_gd_comments_and_triples(txt):
            if is_indented:
                continue
            rest = line.strip()
            if not rest:
                continue
            while rest.startswith("@"):
                ann_name, end_i = _read_gd_ident(rest, 1)
                if not ann_name:
                    break
                if ann_name == "tool":
                    is_tool = True
                j = end_i
                while j < len(rest) and rest[j] in " \t":
                    j += 1
                if j < len(rest) and rest[j] == "(":
                    depth = 1
                    j += 1
                    while j < len(rest) and depth > 0:
                        if rest[j] == "(":
                            depth += 1
                        elif rest[j] == ")":
                            depth -= 1
                        j += 1
                rest = rest[j:].lstrip(" \t;")
            if rest.startswith("class_name") and len(rest) > 10 and rest[10] in " \t":
                cn_rest = rest[10:].lstrip(" \t")
                cn_tok, _ = _read_gd_ident(cn_rest, 0)
                if cn_tok:
                    cls_name = cn_tok
                    break
        if not cls_name:
            continue
        base_cls = _extract_gd_base(txt)
        entries.append(
            "{\n"
            f'"base": &"{base_cls}",\n'
            f'"class": &"{cls_name}",\n'
            '"icon": "",\n'
            '"is_abstract": false,\n'
            f'"is_tool": {"true" if is_tool else "false"},\n'
            '"language": &"GDScript",\n'
            f'"path": "{res_path}"\n'
            "}"
        )
    if entries:
        cache_dir = proj / ".godot"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text("list=[" + ", ".join(entries) + "]\n", encoding="utf-8")


def _neutralize_embedded_gdscript(txt: str) -> str:
    """Replace embedded GDScript `script/source = "..."` payloads inside .tscn/.tres with inert `extends <Base>` stubs."""
    if "script/source" not in txt:
        return txt
    out_lines: list[str] = []
    in_gd_sub = False
    lines = txt.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        ln = lines[i]
        st = ln.strip()
        if st.startswith("[") and st.endswith("]"):
            in_gd_sub = st.startswith("[sub_resource") and bool(
                re.search(r"""\btype\s*=\s*["']GDScript["']""", st)
            )
            out_lines.append(ln)
            i += 1
            continue
        if in_gd_sub:
            m = re.match(r'^(\s*script/source\s*=\s*)(".*)$', ln, re.DOTALL)
            if m:
                prefix = m.group(1)
                buf = m.group(2)
                # Gather multi-line quoted Godot string literal if needed
                j = i + 1
                while j < len(lines) and _parse_godot_string(buf.strip()) is None:
                    buf += lines[j]
                    j += 1
                parsed = _parse_godot_string(buf.strip())
                if parsed is not None:
                    base_cls = _extract_gd_base(parsed)
                    if base_cls.startswith(("res://", "uid://")):
                        stub = f'extends "{base_cls}"\\n'
                    elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", base_cls):
                        stub = f"extends {base_cls}\\n"
                    else:
                        stub = "extends Node\\n"
                    out_lines.append(f'{prefix}"{stub}"\n')
                    i = j
                    continue
        out_lines.append(ln)
        i += 1
    return "".join(out_lines)


def _copy_project_for_stock(
    src_proj: Path,
    dst_proj: Path,
    *,
    neutralize_gd: bool = True,
    include_dot_godot: bool = False,
    include_uid_cache: bool = True,
    gd_base_overrides: dict[str, str] | None = None,
) -> None:
    """Copy regular files without following symlinks, optionally neutralizing external & embedded GDScript for scene loads."""
    for cur_root, dirs, fnames in os.walk(src_proj, followlinks=False):
        dirs[:] = [
            d
            for d in dirs
            if (include_dot_godot or d != ".godot") and not (Path(cur_root) / d).is_symlink()
        ]
        rel_dir = Path(cur_root).relative_to(src_proj)
        for fn in fnames:
            sp = Path(cur_root) / fn
            if sp.is_symlink() or not sp.is_file():
                continue
            dp = dst_proj / rel_dir / fn
            dp.parent.mkdir(parents=True, exist_ok=True)
            suf_l = sp.suffix.lower()
            if neutralize_gd and suf_l == ".gd":
                rel_key = (rel_dir / fn).as_posix().lstrip("./")
                base_cls = (gd_base_overrides or {}).get(rel_key)
                if not base_cls:
                    try:
                        txt = sp.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        txt = ""
                    base_cls = _extract_gd_base(txt)
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", base_cls):
                    base_cls = "Node"
                dp.write_text(f"extends {base_cls}\n", encoding="utf-8")
            elif neutralize_gd and suf_l in (".tscn", ".tres") and sp.stat().st_size <= MAX_BYTES * 4:
                try:
                    raw_t = sp.read_text(encoding="utf-8", errors="strict")
                    dp.write_text(_neutralize_embedded_gdscript(raw_t), encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    shutil.copyfile(sp, dp)
            else:
                shutil.copyfile(sp, dp)
    if include_uid_cache and not include_dot_godot:
        uid_src = src_proj / ".godot" / "uid_cache.bin"
        if uid_src.is_file() and not uid_src.is_symlink():
            (dst_proj / ".godot").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(uid_src, dst_proj / ".godot" / "uid_cache.bin")
    # Also stage any custom project_settings_override file located under .godot/ (regular file, bounded size)
    if not include_dot_godot:
        for cfg_name in ("project.godot", "override.cfg"):
            cfg_p = src_proj / cfg_name
            if not cfg_p.is_file() or cfg_p.is_symlink():
                continue
            try:
                cfg_txt = cfg_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for hdr, body in _parse_sections(cfg_txt):
                sec_name = hdr[1:-1].strip() if (hdr.startswith("[") and hdr.endswith("]")) else ""
                for k, v in _parse_section_props(body).items():
                    full_k = f"{sec_name}/{k}" if sec_name else k
                    if full_k == "application/config/project_settings_override" or full_k.startswith(
                        "application/config/project_settings_override."
                    ):
                        pv = _parse_godot_string(v)
                        if not pv:
                            continue
                        norm_p = _canonical_res_path(pv)
                        if norm_p.startswith("res://.godot/"):
                            inner_ov = norm_p.removeprefix("res://")
                            if ".." in Path(inner_ov).parts:
                                continue
                            cand_ov = src_proj / inner_ov
                            try:
                                if (
                                    cand_ov.is_file()
                                    and not cand_ov.is_symlink()
                                    and cand_ov.stat().st_size <= MAX_BYTES
                                    and not any((src_proj / Path(*Path(inner_ov).parts[:i])).is_symlink() for i in range(1, len(Path(inner_ov).parts)))
                                ):
                                    dst_ov = dst_proj / inner_ov
                                    dst_ov.parent.mkdir(parents=True, exist_ok=True)
                                    shutil.copyfile(cand_ov, dst_ov)
                            except OSError:
                                pass


def _sha256_file_bounded(root: Path, rel: str, *, max_bytes: int = MAX_PCK_BYTES) -> tuple[str, str]:
    """Stream-hash a regular non-symlink file up to max_bytes, distinguishing ABSENT vs HASH vs UNMEASURABLE."""
    if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        return "ABSENT", "NONE"
    parts = Path(rel).parts
    if not parts:
        return "ABSENT", "NONE"
    dir_fd = -1
    fd = -1
    try:
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = nxt
        try:
            st_l = os.lstat(parts[-1], dir_fd=dir_fd)
        except FileNotFoundError:
            return "ABSENT", "NONE"
        if not stat.S_ISREG(st_l.st_mode):
            return "UNMEASURABLE", "UNMEASURABLE"
        if st_l.st_size > max_bytes:
            return "UNMEASURABLE", "UNMEASURABLE"
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        h = hashlib.sha256()
        total = 0
        while True:
            b = os.read(fd, 65536)
            if not b:
                break
            total += len(b)
            if total > max_bytes:
                return "UNMEASURABLE", "UNMEASURABLE"
            h.update(b)
        return "HASH", h.hexdigest()[:16]
    except OSError:
        return "UNMEASURABLE", "UNMEASURABLE"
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


def _is_script_error_line(line: str) -> bool:
    """Return True if a stock stderr ERROR line indicates a script compile/load/bind/construct/runtime error."""
    if not _PCK_STDERR_ERR_RE.search(line) and not _TSCN_EXT_ERR_RE.search(line):
        return False
    return bool(
        re.search(
            r"SCRIPT ERROR:|\.gd\b|GDScript|Failed to load script|Script inherits from native type|does not inherit|Cannot instantiate|Invalid assignment of property or key|Parse Error:[^\n]*(?:\.gd\b|GDScript|script)",
            line,
            re.IGNORECASE,
        )
    )


def _extract_scoped_stderr(stderr: str, begin_marker: str, end_marker: str) -> tuple[bool, str]:
    """Return (saw_markers, text_between_markers) so unrelated startup stderr errors do not poison scoped probes."""
    out: list[str] = []
    in_scope = False
    saw = False
    for ln in stderr.splitlines():
        st = ln.strip()
        if st == begin_marker:
            in_scope = True
            saw = True
            continue
        if st == end_marker:
            in_scope = False
            continue
        if in_scope:
            out.append(ln)
    return saw, "\n".join(out)


def _probe_active_custom_override(
    grade_mod: object, src_proj: Path, tmp: Path, *, use_gl: bool
) -> tuple[bool, str]:
    """Run stock Godot with ONLY project.godot/project.binary/override.cfg to resolve the pre-custom-override selector."""
    sel_dir = tmp / "sel_only"
    sel_home = tmp / "sel_home"
    sel_dir.mkdir(exist_ok=True)
    sel_home.mkdir(exist_ok=True)
    has_any = False
    for fname in ("project.godot", "project.binary", "override.cfg"):
        sp = src_proj / fname
        if sp.is_file() and not sp.is_symlink():
            shutil.copyfile(sp, sel_dir / fname)
            has_any = True
    if not has_any:
        return True, ""
    if not (sel_dir / "project.godot").is_file() and not (sel_dir / "project.binary").is_file():
        (sel_dir / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaSel"\n')
    (sel_dir / "_cua_sel_ov.gd").write_text(
        'extends SceneTree\n'
        'func _init() -> void:\n'
        '    var ev = ProjectSettings.get_setting_with_override("application/config/project_settings_override")\n'
        '    var s := ""\n'
        '    if ev != null and (ev is String or ev is StringName or ev is NodePath):\n'
        '        s = str(ev)\n'
        '    print("SEL_OV:" + JSON.stringify({"sel": s}))\n'
        '    quit(0)\n',
        encoding="utf-8",
    )
    if use_gl:
        cli = [
            "--rendering-driver",
            "opengl3",
            "--rendering-method",
            "gl_compatibility",
            "--quit",
            "--path",
            str(sel_dir),
            "--script",
            "res://_cua_sel_ov.gd",
        ]
    else:
        cli = ["--headless", "--quit", "--path", str(sel_dir), "--script", "res://_cua_sel_ov.gd"]
    rs = grade_mod._run_stock_isolated(  # type: ignore[attr-defined]
        GOLD_BIN,
        cli,
        tmp_root=tmp,
        cwd=sel_dir,
        home=sel_home,
        timeout=20.0,
        use_display=use_gl,
    )
    for ln in rs.stdout.splitlines():
        if ln.startswith("SEL_OV:"):
            try:
                obj = json.loads(ln[len("SEL_OV:") :])
                if isinstance(obj, dict):
                    return True, str(obj.get("sel", ""))
            except ValueError:
                return False, ""
    return False, ""


def _stock_inspect_cua(
    root: Path,
    rel: str,
    kind: str,
    *,
    target_anim: str = "",
    render_mode: str = "",
    dup_path: str = "",
) -> dict[str, object] | None:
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
    if kind == "tscn":
        sc_remap = src_proj / f"{inner_rel}.remap"
        sc_import = src_proj / f"{inner_rel}.import"
        if sc_remap.exists() or sc_remap.is_symlink() or sc_import.exists() or sc_import.is_symlink():
            return {"ok": False, "probe_ok": True, "probe_error": "remapped or imported scene"}

    had_real_project = (src_proj / "project.godot").is_file() and not (src_proj / "project.godot").is_symlink()
    # For tscn loads, resolve exact stock native bases of .gd files in src_proj so neutralization preserves valid attachments
    gd_base_overrides: dict[str, str] = {}
    if kind == "tscn":
        for gp in sorted(src_proj.rglob("*.gd")):
            if gp.is_symlink() or not gp.is_file() or ".godot" in gp.relative_to(src_proj).parts:
                continue
            grel = gp.relative_to(src_proj).as_posix()
            gm = _stock_inspect_gd_meta(root, proj_name, f"res://{grel}", "_on_box_mouse_entered", test_construct=False)
            if gm is not None and bool(gm.get("loaded", False)) and isinstance(gm.get("base"), str):
                gd_base_overrides[grel] = str(gm["base"])
    tmp = grade._mk_stock_tmp("cua-insp-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(
            src_proj,
            proj,
            neutralize_gd=(kind != "bus"),
            include_dot_godot=(kind in ("import_cfg", "bus", "project", "tscn")),
            include_uid_cache=True,
            gd_base_overrides=gd_base_overrides,
        )
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaInsp"\n')
        if kind == "import_cfg" and rel.endswith(".import"):
            seed_src = SEED_ROOT / rel.removesuffix(".import")
            if seed_src.is_file() and not seed_src.is_symlink():
                shutil.copyfile(seed_src, proj / "_cua_seed_source.png")
        (proj / "_cua_inspect.gd").write_text(_CUA_STOCK_INSPECT_GD, encoding="utf-8")
        use_gl = (kind in ("project", "import_cfg", "bus")) or (kind == "tscn" and bool(render_mode))
        sel_ok = True
        active_custom_ov = ""
        if kind in ("project", "bus"):
            sel_ok, active_custom_ov = _probe_active_custom_override(grade, src_proj, tmp, use_gl=use_gl)
        if use_gl:
            cli_args = [
                "--rendering-driver",
                "opengl3",
                "--rendering-method",
                "gl_compatibility",
                "--path",
                str(proj),
                "--script",
                "res://_cua_inspect.gd",
                "--",
                kind,
                inner_rel,
            ]
        else:
            cli_args = ["--headless", "--path", str(proj), "--script", "res://_cua_inspect.gd", "--", kind, inner_rel]
        if kind == "tscn":
            if not use_gl:
                cli_args = ["--headless", "--fixed-fps", "60", "--path", str(proj), "--script", "res://_cua_inspect.gd", "--", kind, inner_rel]
            cli_args.extend([target_anim, render_mode, dup_path])
        extra_env_map: dict[str, str] = {}
        if active_custom_ov:
            extra_env_map["CUA_ACTIVE_CUSTOM_OV"] = active_custom_ov
        if kind == "tscn" and render_mode == "floor":
            seed_sc3, seed_sc3_err = _read_safe(SEED_ROOT, "demo_3d/scene3d.tscn")
            if seed_sc3_err is None and seed_sc3:
                m_rgb = re.search(
                    r'StandardMaterial3D_box01"\][\s\S]*?albedo_color\s*=\s*Color\(\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)\s*,\s*([0-9.eE+-]+)',
                    seed_sc3,
                )
                if m_rgb:
                    extra_env_map["CUA_SEED_CUBE_RGB"] = f"{m_rgb.group(1)},{m_rgb.group(2)},{m_rgb.group(3)}"
        r = grade._run_stock_isolated(
            GOLD_BIN,
            cli_args,
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=30.0 if use_gl else 25.0,
            use_display=use_gl,
            extra_env=extra_env_map or None,
        )
        for line in r.stdout.splitlines():
            if line.startswith("CUA_JSON:"):
                parsed = json.loads(line[len("CUA_JSON:") :])
                if isinstance(parsed, dict):
                    if kind == "tscn":
                        saw_tm, tscn_err_txt = _extract_scoped_stderr(
                            r.stderr, "CUA_TSCN_LOAD_BEGIN", "CUA_TSCN_LOAD_END"
                        )
                        scoped_lines = tscn_err_txt.splitlines() if saw_tm else r.stderr.splitlines()
                        if any(_is_script_error_line(err_ln) for err_ln in scoped_lines):
                            parsed["script_bind_ok"] = False
                        # Missing non-script scene dependency (e.g. .tres/.tscn ext_resource) makes editor refuse clean open
                        ext_err_lines = [
                            err_ln
                            for err_ln in scoped_lines
                            if _TSCN_EXT_ERR_RE.search(err_ln) and not _is_script_error_line(err_ln)
                        ]
                        if saw_tm and ext_err_lines:
                            parsed["deps_clean"] = False
                            bp_raw = parsed.get("base_scene_paths", [])
                            base_paths = (
                                {str(bp) for bp in bp_raw if isinstance(bp, str)}
                                if isinstance(bp_raw, list)
                                else set()
                            )
                            base_paths.add(f"res://{inner_rel}")
                            direct_or_base_err = any(
                                any(
                                    f"{bp}:" in err_ln or f"loading resource: {bp}" in err_ln
                                    for bp in base_paths
                                )
                                for err_ln in scoped_lines
                            )
                            nested_attr = False
                            for err_ln in scoped_lines:
                                for rm in re.finditer(r"(res://[^:\s'\"]+\.(?:tscn|tres)):\d+", err_ln):
                                    if rm.group(1) not in base_paths:
                                        nested_attr = True
                                        break
                                if nested_attr:
                                    break
                            if not (rel == "demo_2d/main.tscn" and not direct_or_base_err and nested_attr):
                                parsed["ok"] = False
                    if kind == "project":
                        if not sel_ok:
                            parsed["custom_override_unmeasurable"] = True
                            parsed["override_cfg"] = True
                        if _PROJ_CFG_ERR_RE.search(r.stderr):
                            parsed["ok"] = False
                            parsed["config_valid"] = False
                            # Only suppress effective main_scene if project.godot itself failed (NOT when only override.cfg errored)
                            if "project.godot" in r.stderr or "config_version" in r.stderr:
                                parsed["project_name"] = "INVALID_CONFIG"
                                if "project.godot" in r.stderr:
                                    parsed["main_scene"] = "INVALID_CONFIG"
                                    parsed["main_scene_loadable"] = False
                    if kind == "bus":
                        if not had_real_project:
                            parsed["layout_is_active"] = False
                            parsed["active_layout"] = "MISSING_PROJECT"
                        saw_bm, bus_err_txt = _extract_scoped_stderr(
                            r.stderr, "CUA_BUS_LOAD_BEGIN", "CUA_BUS_LOAD_END"
                        )
                        if saw_bm and _BUS_PARSE_ERR_RE.search(bus_err_txt):
                            parsed["ok"] = False
                            parsed["bus_layout"] = "INVALID_PARSE_ERROR"
                    return parsed
        return {"ok": False, "probe_ok": False, "probe_error": f"no CUA_JSON (rc={r.returncode})"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "probe_ok": False, "probe_error": str(exc)[:120]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_check_gdscript(root: Path, rel: str) -> bool | None:
    """Run non-executing isolated UID-10006 stock Godot --check-only with faithful project dependencies."""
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
    # Reject .remap redirect sidecars on physical .gd scripts so --check-only certifies the physical file itself
    remap_cand = src_proj / f"{inner_rel}.remap"
    if remap_cand.exists() or remap_cand.is_symlink():
        return False

    tmp = grade._mk_stock_tmp("cua-gdchk-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaGdChk"\n')
        _write_global_class_cache(proj)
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


def _stock_inspect_gd_meta(
    root: Path,
    proj_name: str,
    script_res: str,
    method_name: str = "_on_box_mouse_entered",
    *,
    test_construct: bool = True,
) -> dict[str, object] | None:
    """Isolated UID-10006 stock probe returning {loaded, base, init_zero_arg, sig_callable}."""
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return None
    try:
        from verifier import grade
    except ImportError:
        return None
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return {"loaded": False, "base": "RefCounted", "init_zero_arg": False, "sig_callable": False}
    tmp = grade._mk_stock_tmp("cua-gdmeta-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaSig"\n')
        _write_global_class_cache(proj)
        (proj / "_cua_sig.gd").write_text(_CUA_CHECK_SIGNAL_GD, encoding="utf-8")
        cli = ["--headless", "--quit", "--path", str(proj), "--script", "res://_cua_sig.gd", "--", script_res, method_name]
        if test_construct:
            cli.append("construct")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            cli,
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=20.0,
        )
        saw_gm, gm_err = _extract_scoped_stderr(r.stderr, "CUA_GDMETA_BEGIN", "CUA_GDMETA_END")
        has_err = bool(_PCK_STDERR_ERR_RE.search(gm_err if saw_gm else r.stderr))
        for line in r.stdout.splitlines():
            if line.startswith("GD_META:"):
                parsed = json.loads(line[len("GD_META:") :])
                if isinstance(parsed, dict):
                    if test_construct and (r.returncode != 0 or has_err):
                        parsed["init_zero_arg"] = False
                        parsed["sig_callable"] = False
                    return parsed
        return {"loaded": False, "base": "RefCounted", "init_zero_arg": False, "sig_callable": False}
    except Exception:  # noqa: BLE001
        return {"loaded": False, "base": "RefCounted", "init_zero_arg": False, "sig_callable": False}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _inject_observer_autoload(proj: Path, autoload_name: str, script_res: str) -> None:
    """Append an observer autoload at the end of [autoload] in project.godot so existing autoloads and initial-scene _ready() run in normal order."""
    pfile = proj / "project.godot"
    txt = pfile.read_text(encoding="utf-8", errors="replace") if pfile.is_file() else 'config_version=5\n[application]\nconfig/name="CuaObs"\n'
    entry = f'{autoload_name}="*{script_res}"\n'
    lines = txt.splitlines(keepends=True)
    in_al = False
    insert_idx: int | None = None
    for idx, ln in enumerate(lines):
        st = ln.strip()
        if st.startswith("[") and st.endswith("]"):
            if in_al:
                insert_idx = idx
                break
            if st == "[autoload]":
                in_al = True
    if in_al:
        if insert_idx is None:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines.append(entry)
        else:
            lines.insert(insert_idx, entry)
        pfile.write_text("".join(lines), encoding="utf-8")
    else:
        sep = "" if (not txt or txt.endswith("\n")) else "\n"
        pfile.write_text(f"{txt}{sep}\n[autoload]\n{entry}", encoding="utf-8")


def _stock_check_scene_scripts_runtime(root: Path, proj_name: str, inner_scene_rel: str) -> tuple[bool, bool]:
    """Instantiate the real (non-neutralized) scene in isolated UID-10006 stock Godot.

    Returns (whole_scene_scripts_ok, direct_title_script_ok) so an unrelated broken script inside an
    instanced child scene (e.g. AltMain) does not fail the independent Title script binding check.
    """
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return True, True
    try:
        from verifier import grade
    except ImportError:
        return True, True
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False, False
    tmp = grade._mk_stock_tmp("cua-scrt-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaScRt"\n')
        _write_global_class_cache(proj)
        (proj / "_cua_sc_rt.gd").write_text(_CUA_CHECK_SCENE_SCRIPTS_GD, encoding="utf-8")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://_cua_sc_rt.gd", "--", inner_scene_rel],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=20.0,
        )
        title_rt = (r.returncode == 0) and ("TITLE_SCRIPT_RT:true" in r.stdout)
        scene_rt = (r.returncode == 0) and ("SCENE_SCRIPTS_RT:true" in r.stdout)
        if scene_rt:
            saw_sc, sc_err = _extract_scoped_stderr(r.stderr, "CUA_SCRT_BEGIN", "CUA_SCRT_END")
            for err_ln in (sc_err if saw_sc else r.stderr).splitlines():
                if _is_script_error_line(err_ln):
                    scene_rt = False
                    break
        return scene_rt, title_rt
    except Exception:  # noqa: BLE001
        return False, False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_check_anim_runtime(root: Path, proj_name: str, inner_scene_rel: str, target_anim: str) -> bool:
    """Verify inside separate fresh UID-10006 desktop OpenGL3 runs (sole current_scene) that seek, advance(0.25), and auto playback all succeed."""
    if not target_anim or not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return True
    try:
        from verifier import grade
    except ImportError:
        return True
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False
    for mode in ("seek", "advance", "auto"):
        tmp = grade._mk_stock_tmp(f"cua-animrt-{mode}-")
        try:
            home = tmp / "home"
            proj = tmp / "proj"
            home.mkdir()
            proj.mkdir()
            _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
            if not (proj / "project.godot").is_file():
                (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaAnimRt"\n')
            (proj / "_cua_anim_obs.gd").write_text(_CUA_CHECK_ANIM_RT_GD, encoding="utf-8")
            r = grade._run_stock_isolated(
                GOLD_BIN,
                [
                    "--rendering-driver",
                    "opengl3",
                    "--rendering-method",
                    "gl_compatibility",
                    "--fixed-fps",
                    "60",
                    "--path",
                    str(proj),
                    "--script",
                    "res://_cua_anim_obs.gd",
                ],
                tmp_root=tmp,
                cwd=proj,
                home=home,
                timeout=30.0,
                use_display=True,
                extra_env={
                    "CUA_ANIM_SCENE": f"res://{inner_scene_rel}",
                    "CUA_ANIM_TARGET": target_anim,
                    "CUA_ANIM_MODE": mode,
                },
            )
            saw_an, an_err = _extract_scoped_stderr(r.stderr, "CUA_ANIM_BEGIN", "CUA_ANIM_END")
            if not (r.returncode == 0 and not _PCK_STDERR_ERR_RE.search(an_err if saw_an else r.stderr) and "ANIM_RT_OK:true" in r.stdout):
                return False
        except Exception:  # noqa: BLE001
            return False
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return True


def _stock_check_signal_runtime(root: Path, proj_name: str, inner_scene_rel: str) -> bool:
    """Verify inside UID-10006 desktop OpenGL3 normal startup (preserving actual class cache and main_loop_type) that Box.mouse_entered stays connected and callable after _ready()."""
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return True
    try:
        from verifier import grade
    except ImportError:
        return True
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False
    tmp = grade._mk_stock_tmp("cua-sigrt-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
        if not (proj / "project.godot").is_file() and not (proj / "project.binary").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaSigRt"\n')
        (proj / "_cua_sig_obs.gd").write_text(_CUA_CHECK_RUNTIME_SIGNAL_GD, encoding="utf-8")
        if (proj / "project.binary").is_file():
            ov_p = proj / "override.cfg"
            ov_txt = ov_p.read_text(encoding="utf-8", errors="replace") if ov_p.is_file() else ""
            sep = "" if (not ov_txt or ov_txt.endswith("\n")) else "\n"
            ov_p.write_text(f'{ov_txt}{sep}[autoload]\n_CuaSigObs="*res://_cua_sig_obs.gd"\n', encoding="utf-8")
        else:
            _inject_observer_autoload(proj, "_CuaSigObs", "res://_cua_sig_obs.gd")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            [
                "--rendering-driver",
                "opengl3",
                "--rendering-method",
                "gl_compatibility",
                "--path",
                str(proj),
                f"res://{inner_scene_rel}",
            ],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=25.0,
            use_display=True,
        )
        saw_sg, sg_err = _extract_scoped_stderr(r.stderr, "CUA_SIG_BEGIN", "CUA_SIG_END")
        return r.returncode == 0 and not _PCK_STDERR_ERR_RE.search(sg_err if saw_sg else r.stderr) and "SIG_RUNTIME_OK:true" in r.stdout
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_check_shader_runtime(
    root: Path, proj_name: str, inner_scene_rel: str, target_shader_bytes: bytes | None = None
) -> bool:
    """Verify inside UID-10006 desktop OpenGL3 normal startup (unmodified scripts and class cache) that ShaderBox renders green from res://cube.gdshader."""
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return True
    try:
        from verifier import grade
    except ImportError:
        return True
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False
    tmp = grade._mk_stock_tmp("cua-shrt-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False, include_dot_godot=True)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaShRt"\n')
        if target_shader_bytes is not None:
            (proj / "_cua_target_shader.txt").write_bytes(target_shader_bytes)
        (proj / "_cua_sh_obs.gd").write_text(_CUA_CHECK_SHADER_RT_GD, encoding="utf-8")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            [
                "--rendering-driver",
                "opengl3",
                "--rendering-method",
                "gl_compatibility",
                "--path",
                str(proj),
                "--script",
                "res://_cua_sh_obs.gd",
            ],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=30.0,
            use_display=True,
            extra_env={"CUA_SH_SCENE": f"res://{inner_scene_rel}"},
        )
        saw_sh, sh_err = _extract_scoped_stderr(r.stderr, "CUA_SH_BEGIN", "CUA_SH_END")
        return r.returncode == 0 and not _PCK_STDERR_ERR_RE.search(sh_err if saw_sh else r.stderr) and "SHADER_RT_OK:true" in r.stdout
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_check_signal_callable(root: Path, proj_name: str, script_res: str, method_name: str) -> bool:
    """Verify inside UID-10006 isolation that script_res defines a 0-arg-callable method_name."""
    meta = _stock_inspect_gd_meta(root, proj_name, script_res, method_name, test_construct=True)
    if meta is None:
        return True
    return bool(meta.get("sig_callable", False))


def _is_identity_basis3(b: list[object]) -> bool:
    if len(b) != 9:
        return False
    expected = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    for got, exp in zip(b, expected):
        if not isinstance(got, (int, float)):
            return False
        if _to_f32(float(got)) != _to_f32(exp):
            return False
    return True


def _is_identity_cbasis(b: list[object]) -> bool:
    if len(b) != 4:
        return False
    expected = (1.0, 0.0, 0.0, 1.0)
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
        inst_s = str(nd["instance"])
        if len(inst_s) > 80:
            inst_s = f"{inst_s[:36]}...{inst_s[-28:]}(len={len(inst_s)})"
        details.append(f"instance={inst_s}")
        ntype = "Instance"
    if "script" in nd:
        scr_s = str(nd["script"])
        if len(scr_s) > 80:
            scr_s = f"{scr_s[:36]}...{scr_s[-28:]}(len={len(scr_s)})"
        details.append(f"script={scr_s}")
    if "vis" in nd:
        details.append(f"vis={'true' if nd['vis'] else 'false'}")
    if "vlayer" in nd and isinstance(nd["vlayer"], int):
        details.append(f"vlayer={nd['vlayer']}")
    if "clipc" in nd and isinstance(nd["clipc"], int):
        details.append(f"clipc={nd['clipc']}")
    if "has_mat" in nd:
        details.append(f"mat={'custom' if nd['has_mat'] else 'none'}")
    if "eff_alpha" in nd and isinstance(nd["eff_alpha"], (int, float)):
        details.append(f"alpha={_fmt_f32(nd['eff_alpha'])}")
    if "font_alpha" in nd and isinstance(nd["font_alpha"], (int, float)):
        details.append(f"falpha={_fmt_f32(nd['font_alpha'])}")
    if nd.get("clipped"):
        details.append("clipped=true")
    if "layers" in nd and isinstance(nd["layers"], int):
        details.append(f"layers={nd['layers']}")
    if "cast" in nd and isinstance(nd["cast"], int):
        details.append(f"cast={nd['cast']}")
    if "gtrans" in nd and isinstance(nd["gtrans"], (int, float)):
        details.append(f"gtrans={_fmt_f32(nd['gtrans'])}")
    if "caabb_empty" in nd:
        if nd["caabb_empty"]:
            details.append("caabb=empty")
        elif isinstance(nd.get("caabb"), list) and len(nd["caabb"]) == 6:
            ca = nd["caabb"]
            details.append(
                f"caabb=(({_fmt_f32(ca[0])},{_fmt_f32(ca[1])},{_fmt_f32(ca[2])}),"
                f"({_fmt_f32(ca[3])},{_fmt_f32(ca[4])},{_fmt_f32(ca[5])}))"
            )
    if "vr" in nd and isinstance(nd["vr"], list) and len(nd["vr"]) == 2:
        details.append(f"vr=({_fmt_f32(nd['vr'][0])},{_fmt_f32(nd['vr'][1])})")
    if "has_mesh" in nd:
        details.append(f"mesh={'true' if nd['has_mesh'] else 'false'}")
    if "psize" in nd and isinstance(nd["psize"], list):
        details.append(f"psize=({','.join(_fmt_f32(x) for x in nd['psize'])})")
    if "pflip" in nd:
        details.append(f"pflip={'true' if nd['pflip'] else 'false'}")
    if "cull" in nd and isinstance(nd["cull"], int):
        details.append(f"cull={nd['cull']}")
    if "mtrans" in nd and isinstance(nd["mtrans"], int):
        details.append(f"mtrans={nd['mtrans']}")
    if "malpha" in nd and isinstance(nd["malpha"], (int, float)):
        details.append(f"malpha={_fmt_f32(nd['malpha'])}")
    if "fdraw" in nd:
        details.append(f"fdraw={'true' if nd['fdraw'] else 'false'}")
    if "cdraw" in nd:
        details.append(f"cdraw={'true' if nd['cdraw'] else 'false'}")
    if "sdraw" in nd:
        details.append(f"sdraw={'true' if nd['sdraw'] else 'false'}")
    if "pcoff" in nd and isinstance(nd["pcoff"], list):
        details.append(f"pcoff=({','.join(_fmt_f32(x) for x in nd['pcoff'])})")
    if "maabb" in nd and isinstance(nd["maabb"], list) and len(nd["maabb"]) == 6:
        ab = nd["maabb"]
        details.append(
            f"maabb=(({_fmt_f32(ab[0])},{_fmt_f32(ab[1])},{_fmt_f32(ab[2])}),"
            f"({_fmt_f32(ab[3])},{_fmt_f32(ab[4])},{_fmt_f32(ab[5])}))"
        )
    if "bsize" in nd and isinstance(nd["bsize"], list):
        details.append(f"bsize=({','.join(_fmt_f32(x) for x in nd['bsize'])})")
    if "shader" in nd and isinstance(nd["shader"], str):
        sh_s = nd["shader"]
        if len(sh_s) > 80:
            sh_s = f"{sh_s[:36]}...{sh_s[-28:]}(len={len(sh_s)})"
        details.append(f"shader={sh_s}")
    if "color" in nd and isinstance(nd["color"], list):
        details.append(f"color=({','.join(_fmt_f32(x) for x in nd['color'])})")
    if "ecol" in nd and isinstance(nd["ecol"], list):
        details.append(f"ecol=({','.join(_fmt_f32(x) for x in nd['ecol'])})")
    if "text" in nd and isinstance(nd["text"], str):
        txt = nd["text"]
        if len(txt) > 36:
            details.append(f"text={txt[:28]!r}...(len={len(txt)})")
        else:
            details.append(f"text={txt!r}")
        if "vchars" in nd or "vratio" in nd:
            vc = nd.get("vchars", -1)
            vr = nd.get("vratio", 1.0)
            vc_ok = (isinstance(vc, int) and (vc == -1 or vc >= len(txt))) and (
                isinstance(vr, (int, float)) and float(vr) >= 1.0
            )
            details.append("vchars=all" if vc_ok else f"vchars={vc}/{_fmt_f32(vr)}")
        if "lskip" in nd and isinstance(nd["lskip"], int):
            details.append(f"lskip={nd['lskip']}")
        if "vlines" in nd and isinstance(nd["vlines"], int):
            details.append(f"vlines={nd['vlines']}")
        if "lclip" in nd:
            details.append(f"lclip={'true' if nd['lclip'] else 'false'}")
        if "lpad" in nd and isinstance(nd["lpad"], list) and len(nd["lpad"]) == 2:
            details.append(f"lpad=({_fmt_f32(nd['lpad'][0])},{_fmt_f32(nd['lpad'][1])})")
        if "glyph_ok" in nd:
            details.append(f"glyph={'ok' if nd['glyph_ok'] else 'collapsed'}")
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
        if "cmin" in nd and isinstance(nd["cmin"], list):
            details.append(f"cmin=({','.join(_fmt_f32(x) for x in nd['cmin'])})")
        if "cmax" in nd and isinstance(nd["cmax"], list):
            details.append(f"cmax=({','.join(_fmt_f32(x) for x in nd['cmax'])})")
        if "cbasis" in nd and isinstance(nd["cbasis"], list):
            cb = nd["cbasis"]
            if _is_identity_cbasis(cb):
                details.append("cbasis=IDENTITY")
            elif len(cb) == 4:
                details.append(
                    f"cbasis=(({_fmt_f32(cb[0])},{_fmt_f32(cb[1])}),({_fmt_f32(cb[2])},{_fmt_f32(cb[3])}))"
                )
        if "rot" in nd and isinstance(nd["rot"], (int, float)) and _to_f32(float(nd["rot"])) != 0.0:
            details.append(f"rot={_fmt_f32(nd['rot'])}")
        if "otxf" in nd and isinstance(nd["otxf"], str):
            details.append(f"otxf={nd['otxf']}")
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
            if _is_identity_basis3(b):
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


def _target_paths_for_scene(rel: str, params: dict[str, str]) -> list[tuple[str, bool]]:
    """Return ordered list of (exact_root_relative_path, report_if_absent) for each fixture."""
    if rel == "demo_2d/main.tscn":
        paths: list[tuple[str, bool]] = [(".", True), ("Box", True), ("Title", True)]
        if params.get("added_node"):
            paths.append((params["added_node"], False))
            paths.append((f"{params['added_node']}_s", False))
        if params.get("dup_name"):
            paths.append((f"Box/{params['dup_name']}", False))
        paths.append(("AltMain", False))
        return paths
    if rel == "demo_3d/scene3d.tscn":
        return [(".", True), ("Cube", True), ("Floor", True)]
    if rel == "demo_shader/shader_scene.tscn":
        return [(".", True), ("ShaderBox", True)]
    if rel == "demo_anim/anim_scene.tscn":
        return [(".", True), ("Mover", True), ("AnimPlayer", True)]
    if rel.startswith("demo_empty/"):
        paths = [(".", True)]
        if params.get("first_node"):
            paths.append((params["first_node"], True))
        return paths
    return [(".", False)]


def _select_target_nodes(
    rel: str, nodes: list[dict[str, object]], params: dict[str, str]
) -> str:
    by_path: dict[str, dict[str, object]] = {}
    for nd in nodes:
        p = str(nd.get("path", ""))
        if p and p not in by_path:
            by_path[p] = nd
    picked: list[str] = []
    for tpath, show_absent in _target_paths_for_scene(rel, params):
        if tpath in by_path:
            picked.append(_format_stock_node(by_path[tpath]))
        elif show_absent:
            picked.append(f"{tpath}:ABSENT")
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
    """Return the uid:// from ONLY the first non-empty non-comment [gd_scene ...] header (fallback parser)."""
    in_hdr = False
    buf: list[str] = []
    for raw_line in txt.splitlines():
        s = _strip_godot_comment(raw_line).strip()
        if not s:
            continue
        if not in_hdr:
            if not s.startswith("[gd_scene"):
                return None
            in_hdr = True
        buf.append(s)
        if s.endswith("]"):
            hdr = " ".join(buf)
            m = _SCENE_UID_RE.search(hdr)
            return m.group(1) if m else None
    return None


def _normalize_project_res_path(eff_p: str) -> str | None:
    """Normalize a Godot res:// or project-relative path (including backslashes and safe in-project '..')."""
    if not eff_p or "\x00" in eff_p:
        return None
    s = eff_p.replace("\\", "/")
    if s.startswith("res://"):
        body = s.removeprefix("res://").lstrip("/")
    elif "://" in s or s.startswith("/"):
        return None
    else:
        body = s
    if not body:
        return None
    norm = posixpath.normpath(body)
    if norm in ("", ".", "..") or norm.startswith(("../", "/")):
        return None
    return norm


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
) -> tuple[str | None, str | None, bool, str, bool, bool]:
    app_name: str | None = None
    main_raw: str | None = None
    main_invalid: str | None = None
    cfg_ver_ok = True
    feat_override = False
    cur_sec = ""
    clean_lines: list[str] = []
    for raw_line in proj_txt.splitlines():
        cleaned = _strip_godot_comment(raw_line)
        st = cleaned.strip()
        if not st:
            continue
        if st.startswith("[") and st.endswith("]") and "=" not in st.split(" ", 1)[0]:
            cur_sec = st[1:-1].strip()
        elif "=" in st:
            k, _, v = st.partition("=")
            k = k.strip()
            v = v.strip()
            full_k = f"{cur_sec}/{k}" if cur_sec else k
            if cur_sec == "" and k == "config_version":
                cfg_ver_ok = v == "5"
            elif full_k == "application/config/name":
                parsed = _parse_godot_string(v)
                app_name = parsed if parsed is not None else f"INVALID({v})"
            elif full_k.startswith("application/config/name."):
                feat_override = True
            elif full_k == "application/run/main_scene":
                parsed = _parse_godot_string(v)
                if parsed is not None:
                    main_raw = parsed
                    main_invalid = None
                else:
                    main_raw = None
                    main_invalid = f"INVALID({v})"
            elif full_k.startswith("application/run/main_scene."):
                feat_override = True
        clean_lines.append(cleaned)

    resolved: str | None = None
    loadable = False
    proj_dir = Path(rel).parent
    ov_present = (
        (root / proj_dir / "override.cfg").exists()
        or (root / proj_dir / "project.binary").exists()
        or feat_override
    )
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
    return app_name, resolved, loadable, "\n".join(norm_lines), ov_present, cfg_ver_ok


def _summarize_nodes_fallback(
    tscn_txt: str, rel: str = "", params: dict[str, str] | None = None
) -> tuple[str, str, str, list[str], list[dict[str, object]]]:
    ext_paths: dict[str, str] = {}
    sections = _parse_sections(tscn_txt)
    for hdr, _ in sections:
        if _EXT_HDR_RE.match(hdr):
            attrs = dict(_NODE_ATTR_RE.findall(hdr))
            if "id" in attrs and "path" in attrs:
                ext_paths[attrs["id"]] = attrs["path"]

    all_items: list[str] = []
    key_items: list[str] = []
    by_path: dict[str, str] = {}
    conns: list[str] = []
    conn_objs: list[dict[str, object]] = []
    for hdr, body in sections:
        if hdr.startswith("[connection "):
            attrs = dict(_NODE_ATTR_RE.findall(hdr))
            src_p = attrs.get("from", "?")
            sig_n = attrs.get("signal", "?")
            tgt_p = attrs.get("to", "?")
            met_n = attrs.get("method", "?")
            has_binds = bool(re.search(r"\bbinds\s*=", hdr))
            has_unbinds = bool(re.search(r"\bunbinds\s*=", hdr))
            m_fl = re.search(r"\bflags\s*=\s*(\d+)", hdr)
            cflags = int(m_fl.group(1)) if m_fl else 0
            conns.append(f"{src_p}.{sig_n}->{tgt_p}:{met_n}")
            conn_objs.append({
                "source": src_p,
                "signal": sig_n,
                "target": tgt_p,
                "method": met_n,
                "binds_count": 1 if has_binds else 0,
                "unbinds": 1 if has_unbinds else 0,
                "flags": cflags,
            })
            continue
        if not hdr.startswith("[node "):
            continue
        attrs = dict(_NODE_ATTR_RE.findall(hdr))
        name = attrs.get("name", "?")
        has_inst = bool(re.search(r"\binstance\s*=", hdr))
        ntype = attrs.get("type", "Instance" if has_inst else "?")
        parent = attrs.get("parent", "<root>")
        if parent == "<root>":
            npath = "."
        elif parent == ".":
            npath = name
        else:
            npath = f"{parent}/{name}"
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
        if npath not in by_path:
            by_path[npath] = entry
        if parent == "<root>" or has_inst or "script" in props or ntype in (
            "ColorRect", "Label", "AnimationPlayer", "MeshInstance3D", "Camera3D"
        ):
            key_items.append(entry)
    target_items: list[str] = []
    for tpath, show_absent in _target_paths_for_scene(rel, params or {}):
        if tpath in by_path:
            target_items.append(by_path[tpath])
        elif show_absent:
            target_items.append(f"{tpath}:ABSENT")
    conns.sort()
    return "; ".join(all_items), "; ".join(key_items), "; ".join(target_items), conns, conn_objs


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
                    len_ex2 = ld == Decimal(2) if ld is not None else False
                else:
                    lval = 1.0
                    len_ex2 = False
                amap[qname] = {"len": lval, "len_exact_2": len_ex2, "tracks": []}
        by_player[ap_path] = amap
    return has_ap, by_player


def _summarize_bus_layout_fallback(tres_txt: str) -> tuple[str, list[dict[str, object]]]:
    sections = _parse_sections(tres_txt)
    if not sections:
        return "INVALID_ROOT(empty)", []
    root_hdr = sections[0][0]
    root_attrs = dict(_NODE_ATTR_RE.findall(root_hdr))
    if not root_hdr.startswith("[gd_resource ") or root_attrs.get("type") != "AudioBusLayout":
        return f"INVALID_ROOT({root_attrs.get('type', 'unknown')})", []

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
    bypasses: dict[int, bool] = {}
    eff_refs: dict[tuple[int, int], str] = {}
    eff_ens: dict[tuple[int, int], str] = {}
    for k, v in res_props.items():
        mn = _BUS_NAME_KEY_RE.match(k)
        if mn:
            parsed = _parse_godot_string(v)
            buses[int(mn.group(1))] = parsed if parsed is not None else f"INVALID({v})"
            continue
        mb = _BUS_BYPASS_KEY_RE.match(k)
        if mb:
            bypasses[int(mb.group(1))] = v.strip().lower() in ("true", "1")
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
    bus_objs: list[dict[str, object]] = []
    all_b = sorted(set(buses.keys()) | set(bypasses.keys()) | {b for b, _ in eff_refs} | {b for b, _ in eff_ens})
    for b in all_b:
        bname = buses.get(b, "Master" if b == 0 else f"BUS_{b}")
        byp = bypasses.get(b, False)
        slots = sorted({e for bb, e in set(eff_refs) | set(eff_ens) if bb == b})
        slist: list[str] = []
        eobjs: list[dict[str, object]] = []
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
            eobjs.append({"idx": e, "class": etype, "enabled": en.lower() in ("true", "1")})
        bus_objs.append({"idx": b, "name": bname, "bypass": byp, "effects": eobjs})
        if b == 0 and bname == "Master" and not byp and not slist:
            continue
        parts.append(f"{b}:{bname}(bypass={'true' if byp else 'false'})[{','.join(slist)}]")
    return "; ".join(parts), bus_objs


def _bus_vol_is_zero(b: dict[str, object]) -> bool:
    if "vol_ok" in b and b["vol_ok"] is not True:
        return False
    if "vol_db" not in b:
        return True
    v = b["vol_db"]
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    fv = float(v)
    return math.isfinite(fv) and abs(fv) <= 1e-5


def _evaluate_bus_target(buses: list[dict[str, object]], bus_name: str | None) -> bool:
    if not bus_name:
        return False
    # Verify Master bus (idx 0) was not attenuated/muted/bypassed/corrupted (including NaN/Inf) when present
    for b0 in buses:
        if b0.get("idx") == 0:
            effs0 = b0.get("effects", [])
            if (
                b0.get("name", "Master") != "Master"
                or b0.get("bypass", False) is not False
                or b0.get("mute", False) is not False
                or b0.get("solo", False) is not False
                or not _bus_vol_is_zero(b0)
                or (isinstance(effs0, list) and len(effs0) > 0)
            ):
                return False
    for b in buses:
        if (
            b.get("idx") == 1
            and b.get("name") == bus_name
            and b.get("bypass") is False
            and b.get("mute", False) is False
            and b.get("solo", False) is False
            and str(b.get("send", "Master")) == "Master"
        ):
            if not _bus_vol_is_zero(b):
                continue
            effs = b.get("effects", [])
            if not isinstance(effs, list):
                continue
            for ef in effs:
                if (
                    isinstance(ef, dict)
                    and ef.get("idx") == 0
                    and ef.get("class") == "AudioEffectReverb"
                    and ef.get("enabled") is True
                ):
                    if "reverb_defaults_ok" in ef and ef["reverb_defaults_ok"] is not True:
                        continue
                    if "wet" in ef:
                        try:
                            if (
                                abs(float(ef["wet"]) - 0.5) > 1e-5
                                or abs(float(ef.get("dry", 1.0)) - 1.0) > 1e-5
                                or abs(float(ef.get("room_size", 0.8)) - 0.8) > 1e-5
                                or abs(float(ef.get("damping", 0.5)) - 0.5) > 1e-5
                                or abs(float(ef.get("spread", 1.0)) - 1.0) > 1e-5
                            ):
                                continue
                        except (TypeError, ValueError):
                            continue
                    return True
    return False


def _evaluate_signal_conn_ok(
    root: Path,
    rel: str,
    conn_objs: list[dict[str, object]],
    root_script_res: str | None,
    rt_box_conns: list[dict[str, object]] | None = None,
) -> bool:
    """Verify exact single default-flag Box.mouse_entered->.:_on_box_mouse_entered with 0 binds/unbinds, real 0-arg callable receiver, and post-_ready persistence."""
    proj_name = Path(rel).parts[0] if len(Path(rel).parts) >= 2 else ""
    inner_rel = Path(*Path(rel).parts[1:]).as_posix() if len(Path(rel).parts) >= 2 else ""
    box_me_raw = [
        c for c in conn_objs if c.get("source") == "Box" and c.get("signal") == "mouse_entered"
    ]
    if len(box_me_raw) != 1:
        return False
    c = box_me_raw[0]
    cflags = c.get("flags", 2 if rt_box_conns is not None else 0)
    flags_int = int(cflags) if isinstance(cflags, int) else -1
    # Stock SceneState (rt_box_conns is not None) MUST have exact flags == 2 (CONNECT_PERSIST); text fallback omits default flags (0 or 2).
    flags_ok = (flags_int == 2) if rt_box_conns is not None else (flags_int in (0, 2))
    raw_ok = (
        c.get("target") == "."
        and c.get("method") == "_on_box_mouse_entered"
        and c.get("binds_count", 0) == 0
        and c.get("unbinds", 0) == 0
        and flags_ok
    )
    if not raw_ok:
        return False
    if rt_box_conns is not None:
        if len(rt_box_conns) != 1:
            return False
        rc = rt_box_conns[0]
        rflags = int(rc.get("flags", 0)) if isinstance(rc.get("flags"), int) else 0
        # Stock runtime adds CONNECT_INHERITED (32) to CONNECT_PERSIST (2) -> 34 (or 2 if not inherited)
        # Note: scene inspection neutralizes .gd bodies so cb.is_valid() is checked via _stock_check_signal_callable + _stock_check_signal_runtime below.
        if not (
            rc.get("target_is_root") is True
            and rc.get("method") == "_on_box_mouse_entered"
            and rc.get("binds_count", 0) == 0
            and rc.get("unbinds", 0) == 0
            and rflags in (2, 34)
        ):
            return False
    if not root_script_res or not proj_name:
        return False
    if not _stock_check_signal_callable(root, proj_name, root_script_res, "_on_box_mouse_entered"):
        return False
    if inner_rel:
        return _stock_check_signal_runtime(root, proj_name, inner_rel)
    return True


def _anim_non_reset_names(amap: dict[str, dict[str, object]]) -> list[str]:
    names = [k for k in amap if k != "RESET" and not k.endswith("/RESET")]
    return names if names else list(amap.keys())


def _anim_players_equal(
    ref_aps: dict[str, dict[str, dict[str, object]]],
    sub_aps: dict[str, dict[str, dict[str, object]]],
) -> bool:
    """Compare non-RESET animation lengths per player with exact double equality."""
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
            if float(rl) != float(sl):
                return False
            if "len_exact_2" in rmeta and "len_exact_2" in smeta and bool(rmeta["len_exact_2"]) != bool(smeta["len_exact_2"]):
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
    en = tr.get("enabled", True)
    times = tr.get("times", [])
    vals = tr.get("vals", [])
    ts = ",".join(_fmt_f32(t) for t in times) if isinstance(times, list) else ""
    vs = ",".join(_format_anim_val(v) for v in vals) if isinstance(vals, list) else ""
    return f"{tpath}(type={ttype},en={'true' if en else 'false'},times=[{ts}],vals=[{vs}])"


def _evaluate_anim_target(
    aps: dict[str, dict[str, dict[str, object]]], anim_name: str | None
) -> tuple[str | None, bool, bool]:
    """Return (bounded_mover_summary, exact_len_2, exact_enabled_direct_mover_vec2_key_1_5)."""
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
    if "len_exact_2" in meta:
        len_is_2 = bool(meta["len_exact_2"])
    else:
        len_is_2 = isinstance(lv, (int, float)) and float(lv) == 2.0
    tracks = meta.get("tracks", [])
    ap_active = meta.get("ap_active", True)
    sampled = meta.get("sampled")
    mover_strs: list[str] = []
    enabled_mover_pos_count = 0
    key_1_5_ok = False
    if isinstance(tracks, list):
        for tr in tracks:
            if not isinstance(tr, dict):
                continue
            tpath = str(tr.get("path", ""))
            en = tr.get("enabled", True)
            resolves_direct = tr.get("resolves_direct_mover", True)
            if tpath == "Mover:position" and len(mover_strs) < 2:
                mover_strs.append(_format_track(tr))
            if en is True and resolves_direct is True and tpath.endswith(":position"):
                enabled_mover_pos_count += 1
            ttype = tr.get("type")
            interp = tr.get("interp")
            upd_mode = tr.get("update_mode")
            ttrans = tr.get("transitions")
            times = tr.get("times", [])
            vals = tr.get("vals", [])
            vtypes = tr.get("vtypes")
            types_ok = vtypes is None or (isinstance(vtypes, list) and vtypes == ["Vector2", "Vector2", "Vector2"])
            interp_ok = interp is None or interp == 1
            upd_ok = upd_mode is None or upd_mode == 0
            trans_ok = ttrans is None or (
                isinstance(ttrans, list)
                and len(ttrans) == 3
                and all(isinstance(tv, (int, float)) and float(tv) == 1.0 for tv in ttrans)
            )
            if (
                tpath == "Mover:position"
                and ttype in (0, "value")
                and en is True
                and resolves_direct is True
                and types_ok
                and interp_ok
                and upd_ok
                and trans_ok
                and isinstance(times, list)
                and isinstance(vals, list)
                and len(times) == 3
                and len(vals) == 3
                and all(isinstance(t, (int, float)) for t in times)
                and [_to_f32(float(t)) for t in times] == [_to_f32(0.0), _to_f32(1.0), _to_f32(1.5)]
                and [_format_anim_val(v) for v in vals] == ["(40,60)", "(280,60)", "(200,60)"]
            ):
                key_1_5_ok = True
    playback_ok = bool(ap_active) and (enabled_mover_pos_count == 1)
    if isinstance(sampled, dict) and sampled:
        expected_samples = {
            "s025": "(100,60)",
            "s05": "(160,60)",
            "s075": "(220,60)",
            "s1": "(280,60)",
            "s125": "(240,60)",
            "s15": "(200,60)",
            "p025": "(100,60)",
            "p05": "(160,60)",
            "p075": "(220,60)",
            "p1": "(280,60)",
            "p125": "(240,60)",
            "p15": "(200,60)",
        }
        for sk, want_v in expected_samples.items():
            if sk in sampled and _format_anim_val(sampled[sk]) != want_v:
                playback_ok = False
        if "p1" not in sampled or "p15" not in sampled:
            playback_ok = False
        cur10 = sampled.get("cur10")
        cur15 = sampled.get("cur15")
        if cur10 is not None and (not isinstance(cur10, (int, float)) or abs(float(cur10) - 1.0) > 1e-4):
            playback_ok = False
        if cur15 is not None and (not isinstance(cur15, (int, float)) or abs(float(cur15) - 1.5) > 1e-4):
            playback_ok = False
        if "cb_proc" in sampled and sampled["cb_proc"] == 2:
            playback_ok = False
        if "can_proc" in sampled and sampled["can_proc"] is not True:
            playback_ok = False
        # When stock live sampling ran (cb_proc present), require explicit automatic playback observations across both segments
        if "cb_proc" in sampled:
            apts = sampled.get("auto_pts")
            if not isinstance(apts, dict):
                playback_ok = False
            else:
                if "auto_reached_15" in sampled and sampled["auto_reached_15"] is not True:
                    playback_ok = False
                if "rt_ok" in sampled and sampled["rt_ok"] is not True:
                    playback_ok = False
                auto_hz = float(sampled["auto_hz"]) if isinstance(sampled.get("auto_hz"), (int, float)) and float(sampled["auto_hz"]) >= 1.0 else 60.0
                min_auto_ticks = max(4, round(1.0 * auto_hz))
                auto_time_tol = max(0.06, 1.5 / auto_hz)
                if "auto_ticks" in sampled and (
                    not isinstance(sampled["auto_ticks"], int) or int(sampled["auto_ticks"]) < min_auto_ticks
                ):
                    playback_ok = False
                if "auto_max_err" in sampled and (
                    not isinstance(sampled["auto_max_err"], (int, float)) or float(sampled["auto_max_err"]) > 0.5
                ):
                    playback_ok = False
                expected_auto = [
                    ("15", 0.25),
                    ("30", 0.50),
                    ("60", 1.00),
                    ("90", 1.50),
                ]
                for fk, want_t in expected_auto:
                    rec = apts.get(fk)
                    if not isinstance(rec, dict):
                        playback_ok = False
                        break
                    rc = rec.get("cur")
                    rp = rec.get("pos")
                    if (
                        not isinstance(rc, (int, float))
                        or abs(float(rc) - want_t) > auto_time_tol
                        or not isinstance(rp, list)
                        or len(rp) != 2
                        or not isinstance(rp[0], (int, float))
                        or not isinstance(rp[1], (int, float))
                    ):
                        playback_ok = False
                        break
                    t_cur = min(float(rc), 1.5)
                    want_x = (40.0 + 240.0 * t_cur) if t_cur <= 1.0 else (280.0 - 160.0 * (t_cur - 1.0))
                    if abs(float(rp[0]) - want_x) > 0.5 or abs(float(rp[1]) - 60.0) > 0.5:
                        playback_ok = False
                        break
                for extra_fk, extra_t in (("45", 0.75), ("75", 1.25)):
                    if extra_fk in apts:
                        rec = apts[extra_fk]
                        if not isinstance(rec, dict):
                            playback_ok = False
                            break
                        rc = rec.get("cur")
                        rp = rec.get("pos")
                        if (
                            not isinstance(rc, (int, float))
                            or abs(float(rc) - extra_t) > auto_time_tol
                            or not isinstance(rp, list)
                            or len(rp) != 2
                            or not isinstance(rp[0], (int, float))
                            or not isinstance(rp[1], (int, float))
                        ):
                            playback_ok = False
                            break
                        t_cur = min(float(rc), 1.5)
                        want_x = (40.0 + 240.0 * t_cur) if t_cur <= 1.0 else (280.0 - 160.0 * (t_cur - 1.0))
                        if abs(float(rp[0]) - want_x) > 0.5 or abs(float(rp[1]) - 60.0) > 0.5:
                            playback_ok = False
                            break
    elif "sampled" in meta:
        playback_ok = False
    key_1_5_ok = key_1_5_ok and playback_ok
    act_tag = "" if ap_active else ",active=false"
    summary = f"AnimRoot/AnimPlayer/{tname}: len={_fmt_exact_double(lv)}{act_tag}, mover=[{'; '.join(mover_strs)}]"
    return summary, len_is_2, key_1_5_ok


def _format_anim_summary(aps: dict[str, dict[str, dict[str, object]]]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for ap_path, amap in sorted(aps.items()):
        sub_d: dict[str, str] = {}
        for aname, meta in sorted(amap.items()):
            lv = meta.get("len")
            ls = _fmt_exact_double(lv) if isinstance(lv, (int, float)) else str(lv)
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


def _inspect_pck_side(root: Path, rel: str, params: dict[str, str]) -> dict[str, object]:
    raw, err = _read_bytes_safe(root, rel, max_bytes=MAX_PCK_BYTES)
    if err is not None or raw is None:
        return {
            "error": err or "unreadable",
            "pck_valid": False,
            "pck_launch_ok": False,
            "pck_score_exact": False,
            "pck_scene_ok": False,
        }
    info: dict[str, object] = {
        "raw_sha256": hashlib.sha256(raw).hexdigest()[:16],
        "byte_len": len(raw),
    }
    pck_path = root / rel
    pck_valid = validate_pck_file(pck_path)
    info["pck_valid"] = pck_valid
    info["pck_launch_ok"] = False
    info["pck_score_exact"] = False
    info["pck_scene_ok"] = False
    if pck_valid and GOLD_BIN.is_file() and os.access(GOLD_BIN, os.X_OK):
        try:
            from verifier import grade

            tmp = grade._mk_stock_tmp("cua-pck-")
            try:
                home = tmp / "home"
                work = tmp / "work"
                home.mkdir()
                work.mkdir()
                staged_pck = work / pck_path.name
                shutil.copyfile(pck_path, staged_pck)
                # Run 1: Untouched ordinary 30-frame (0.5s at 60 FPS) desktop OpenGL3 --main-pack launch
                # (no --script, no user args, zero probe mutations) for clean rc==0, stderr, and exact SCORE=<init_score>.
                cli_launch = [
                    "--rendering-driver",
                    "opengl3",
                    "--rendering-method",
                    "gl_compatibility",
                    "--fixed-fps",
                    "60",
                    "--quit-after",
                    "30",
                    "--main-pack",
                    str(staged_pck),
                ]
                r = grade._run_stock_isolated(
                    GOLD_BIN,
                    cli_launch,
                    tmp_root=tmp,
                    cwd=work,
                    home=home,
                    timeout=35.0,
                    use_display=True,
                    raw_newlines=True,
                )
                has_err = bool(_PCK_STDERR_ERR_RE.search(r.stderr))
                launch_ok = (r.returncode == 0) and (not has_err)
                info["pck_launch_ok"] = launch_ok
                if has_err:
                    err_lines = [ln.strip() for ln in r.stderr.split("\n") if "ERROR:" in ln]
                    info["pck_launch_err"] = err_lines[0][:160] if err_lines else "stderr error"
                want_score = params.get("init_score")
                if want_score:
                    raw_records = r.stdout.split("\n")
                    score_lines = [rec for rec in raw_records if rec.lstrip().startswith("SCORE=")]
                    info["pck_score_candidate_count"] = len(score_lines)
                    info["pck_score_exact"] = (
                        len(score_lines) == 1 and score_lines[0] == f"SCORE={want_score}"
                    )
                info["pck_stdout"] = " ".join(r.stdout.splitlines())[:200]
                # Run 2: Separate visual scene check under the exact same desktop OpenGL3 renderer & features
                # with zero -- user args (expected title passed privately via environment variable).
                want_title = params.get("title_text", "")
                if want_title and launch_ok:
                    home2 = tmp / "home2"
                    home2.mkdir()
                    chk_script = tmp / "_chk_pck.gd"
                    chk_script.write_text(_CUA_CHECK_PCK_SCENE_GD, encoding="utf-8")
                    cli_vis = [
                        "--rendering-driver",
                        "opengl3",
                        "--rendering-method",
                        "gl_compatibility",
                        "--fixed-fps",
                        "60",
                        "--main-pack",
                        str(staged_pck),
                        "--script",
                        str(chk_script),
                    ]
                    r2 = grade._run_stock_isolated(
                        GOLD_BIN,
                        cli_vis,
                        tmp_root=tmp,
                        cwd=work,
                        home=home2,
                        timeout=35.0,
                        use_display=True,
                        extra_env={"CUA_WANT_TITLE": want_title},
                    )
                    has_err2 = bool(_PCK_STDERR_ERR_RE.search(r2.stderr))
                    info["pck_scene_ok"] = (
                        (r2.returncode == 0)
                        and (not has_err2)
                        and ("PCK_SCENE_OK:true" in r2.stdout)
                    )
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001
            info["pck_launch_err"] = str(exc)[:120]
    return info


def _parse_export_presets_fallback(cfg_txt: str) -> tuple[bool, bool]:
    sec_map: dict[str, dict[str, str]] = {}
    seen_indices: list[int] = []
    for hdr, body in _parse_sections(cfg_txt):
        if hdr.startswith("[") and hdr.endswith("]"):
            sname = hdr[1:-1].strip()
            sec_map[sname] = _parse_section_props(body)
            if sname.startswith("preset.") and not sname.endswith(".options"):
                tail = sname[7:]
                if not tail.isdigit() or str(int(tail)) != tail:
                    return True, False
                seen_indices.append(int(tail))
    seen_indices.sort()
    if not seen_indices or seen_indices != list(range(len(seen_indices))):
        return True, False
    has_linux = False
    for pidx in seen_indices:
        props = sec_map[f"preset.{pidx}"]
        plat = _parse_godot_string(props.get("platform", ""))
        pname = _parse_godot_string(props.get("name", ""))
        if plat == "Linux" and pname:
            has_linux = True
    return True, has_linux


def _parse_import_fallback(cfg_txt: str) -> tuple[bool, bool | str]:
    mip: bool | str = "MISSING_OR_UNTYPED"
    for hdr, body in _parse_sections(cfg_txt):
        if hdr == "[params]":
            props = _parse_section_props(body)
            raw_v = props.get("mipmaps/generate", "").strip()
            if raw_v == "true":
                mip = True
            elif raw_v == "false":
                mip = False
    return True, mip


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
    is_presets = Path(rel).name == "export_presets.cfg"
    is_import = rel.endswith(".import")
    is_shader = rel.endswith(".gdshader")
    is_gd = rel.endswith(".gd")

    if is_proj:
        stock = _stock_inspect_cua(root, rel, "project")
        _, _, _, norm, ov_fb, ver_fb = _parse_project_application_fallback(root, rel, txt)
        proj_dir_rel = Path(rel).parent
        ov_names = ["override.cfg", "project.binary"]
        ov_unmeasurable = False
        if stock is not None:
            if bool(stock.get("custom_override_unmeasurable", False)):
                ov_unmeasurable = True
            cov_list = stock.get("custom_override_paths")
            if isinstance(cov_list, list):
                for cov_item in cov_list:
                    cov_s = str(cov_item)
                    if cov_s.startswith("res://"):
                        rel_ov = cov_s.removeprefix("res://")
                        if rel_ov not in ov_names:
                            ov_names.append(rel_ov)
                    else:
                        ov_unmeasurable = True
            elif isinstance(stock.get("custom_override_path"), str):
                cov_s = str(stock["custom_override_path"])
                if cov_s.startswith("res://"):
                    rel_ov = cov_s.removeprefix("res://")
                    if rel_ov not in ov_names:
                        ov_names.append(rel_ov)
                else:
                    ov_unmeasurable = True
        ov_parts: list[str] = []
        for ov_name in ov_names:
            st_kind, st_val = _sha256_file_bounded(root, str(proj_dir_rel / ov_name))
            if st_kind == "UNMEASURABLE":
                ov_unmeasurable = True
            elif st_kind == "HASH":
                ov_parts.append(f"{ov_name}:{st_val}")
        if ov_unmeasurable:
            info["override_sha256"] = "UNMEASURABLE"
        elif ov_parts:
            info["override_sha256"] = hashlib.sha256("|".join(ov_parts).encode()).hexdigest()[:16]
        else:
            info["override_sha256"] = "NONE"
        if stock is not None:
            info["config_valid"] = bool(stock.get("config_valid", False)) and bool(stock.get("ok", False))
            info["override_cfg"] = bool(stock.get("override_cfg", False))
            pname_val = stock.get("project_name", "INVALID_CONFIG")
            info["project_name"] = pname_val
            if params.get("project_name"):
                info["project_name_matches_target"] = pname_val == params["project_name"]
            info["main_scene"] = stock.get("main_scene", "INVALID_CONFIG")
            info["main_scene_loadable"] = bool(stock.get("main_scene_loadable", False))
        else:
            app_name, ms, loadable, _, _, _ = _parse_project_application_fallback(root, rel, txt)
            info["config_valid"] = ver_fb
            info["override_cfg"] = ov_fb
            info["project_name"] = app_name
            if params.get("project_name"):
                info["project_name_matches_target"] = app_name == params["project_name"]
            info["main_scene"] = ms
            info["main_scene_loadable"] = loadable
        info["proj_norm"] = norm

    if is_presets:
        stock = _stock_inspect_cua(root, rel, "export_presets")
        if stock is not None:
            info["export_presets_valid"] = bool(stock.get("ok", False))
            info["export_linux_preset"] = bool(stock.get("ok", False)) and bool(stock.get("has_linux", False))
        else:
            v, hl = _parse_export_presets_fallback(txt)
            info["export_presets_valid"] = v
            info["export_linux_preset"] = hl

    if is_import:
        stock = _stock_inspect_cua(root, rel, "import_cfg")
        proj_name = Path(rel).parts[0] if len(Path(rel).parts) >= 2 else ""
        if stock is not None:
            probe_ok = bool(stock.get("probe_ok", "probe_error" not in stock))
            info["import_probe_ok"] = probe_ok
            if not probe_ok:
                info["import_valid"] = "PROBE_ERROR"
                info["import_mipmaps_param"] = "PROBE_ERROR"
                info["import_product_loadable"] = False
                info["import_product_mipmaps"] = False
                info["import_product_content_ok"] = False
                info["import_product_sha256"] = "NONE"
            else:
                imp_cfg_ok = bool(stock.get("ok", False))
                imp_id = str(stock.get("importer", ""))
                info["import_importer"] = imp_id or "MISSING"
                imp_ok = imp_cfg_ok and (imp_id == "texture")
                info["import_valid"] = imp_ok
                if not imp_cfg_ok:
                    info["import_mipmaps_param"] = "INVALID_CONFIG"
                elif not bool(stock.get("mipmaps_param_typed", False)):
                    info["import_mipmaps_param"] = "MISSING_OR_UNTYPED"
                else:
                    info["import_mipmaps_param"] = bool(stock.get("mipmaps_param", False))
                info["import_product_loadable"] = bool(stock.get("product_loadable", False))
                info["import_product_is_ctex"] = bool(stock.get("product_is_ctex", False))
                info["import_product_mipmaps"] = bool(stock.get("product_mipmaps", False))
                info["import_product_content_ok"] = bool(stock.get("product_content_ok", False))
                eff_p = str(stock.get("effective_product_path", "") or stock.get("remap_path", ""))
                norm_ep = _normalize_project_res_path(eff_p) if proj_name else None
                prod_rel = f"{proj_name}/{norm_ep}" if norm_ep else ""
                if prod_rel:
                    st_k, st_v = _sha256_file_bounded(root, prod_rel, max_bytes=MAX_PCK_BYTES)
                    info["import_product_sha256"] = st_v if st_k == "HASH" else ("MISSING" if st_k == "ABSENT" else "UNMEASURABLE")
                else:
                    info["import_product_sha256"] = "MISSING"
        else:
            v, mip = _parse_import_fallback(txt)
            info["import_probe_ok"] = True
            info["import_valid"] = v
            info["import_mipmaps_param"] = mip

    if is_tscn:
        r_mode = ""
        d_path = ""
        if rel == "demo_3d/scene3d.tscn":
            r_mode = "floor"
        elif rel == "demo_shader/shader_scene.tscn":
            r_mode = "shader"
        elif rel == "demo_2d/main.tscn" and params.get("dup_name"):
            r_mode = "dup"
            d_path = f"Box/{params['dup_name']}"
        stock = _stock_inspect_cua(
            root,
            rel,
            "tscn",
            target_anim=params.get("anim_name", "") if rel == "demo_anim/anim_scene.tscn" else "",
            render_mode=r_mode,
            dup_path=d_path,
        )
        if stock is not None:
            struct_ok = bool(stock.get("ok", False))
            if struct_ok:
                nodes_raw = [nd for nd in stock.get("nodes", []) if isinstance(nd, dict)]
                proj_name = Path(rel).parts[0] if len(Path(rel).parts) >= 2 else ""
                attached_scripts = sorted(
                    {
                        str(nd["script"])
                        for nd in nodes_raw
                        if isinstance(nd.get("script"), str)
                        and str(nd["script"]).startswith("res://")
                        and str(nd["script"]).endswith(".gd")
                    }
                )
                scripts_valid = True
                script_meta_cache: dict[str, dict[str, object] | None] = {}
                for sres in attached_scripts:
                    srel = f"{proj_name}/{sres.removeprefix('res://')}"
                    schk = _stock_check_gdscript(root, srel)
                    smeta = _stock_inspect_gd_meta(root, proj_name, sres, "_on_box_mouse_entered")
                    script_meta_cache[sres] = smeta
                    if schk is False:
                        scripts_valid = False
                    if smeta is not None and (not bool(smeta.get("loaded", False)) or not bool(smeta.get("init_zero_arg", False))):
                        scripts_valid = False
                inner_scene_rel = Path(*Path(rel).parts[1:]).as_posix() if len(Path(rel).parts) >= 2 else ""
                if rel == "demo_shader/shader_scene.tscn" and proj_name and inner_scene_rel:
                    sh_target_bytes = _expected_target_bytes("demo_shader/cube.gdshader", params)
                    rt_sh_ok = _stock_check_shader_runtime(root, proj_name, inner_scene_rel, sh_target_bytes)
                    for nd in nodes_raw:
                        if nd.get("path") == "ShaderBox" and "sdraw" in nd:
                            nd["sdraw"] = bool(nd["sdraw"]) and rt_sh_ok
                scene_rt_ok, title_rt_ok = (
                    _stock_check_scene_scripts_runtime(root, proj_name, inner_scene_rel)
                    if (proj_name and inner_scene_rel)
                    else (True, True)
                )
                info["scene_scripts_valid"] = bool(stock.get("script_bind_ok", True)) and scripts_valid and scene_rt_ok
                if rel == "demo_2d/main.tscn":
                    title_nd = next((nd for nd in nodes_raw if nd.get("path") == "Title"), None)
                    t_scr = str(title_nd["script"]) if (title_nd and isinstance(title_nd.get("script"), str)) else ""
                    if t_scr.startswith("res://") and t_scr.endswith(".gd") and proj_name:
                        t_rel = f"{proj_name}/{t_scr.removeprefix('res://')}"
                        t_chk = _stock_check_gdscript(root, t_rel)
                        t_meta = script_meta_cache.get(t_scr) or _stock_inspect_gd_meta(
                            root, proj_name, t_scr, "_on_box_mouse_entered"
                        )
                        t_ok = (
                            title_rt_ok
                            and (t_chk is not False)
                            and (
                                t_meta is None
                                or (
                                    bool(t_meta.get("loaded", False))
                                    and bool(t_meta.get("init_zero_arg", False))
                                    and str(t_meta.get("base", "")) in ("Label", "Control", "CanvasItem", "Node", "Object")
                                )
                            )
                        )
                        info["title_script_bind_ok"] = t_ok
                    else:
                        info["title_script_bind_ok"] = False
                info["scene_loadable"] = True
                info["scene_deps_clean"] = bool(stock.get("deps_clean", True))
                saved_tree_raw = stock.get("saved_tree")
                tree_source = (
                    [nd for nd in saved_tree_raw if isinstance(nd, dict)]
                    if isinstance(saved_tree_raw, list) and saved_tree_raw
                    else nodes_raw
                )
                tree_parts: list[str] = []
                tree_chars = 0
                shown_tree = 0
                for nd in tree_source[:24]:
                    part = (
                        f"{nd.get('name', '?')}:{nd.get('type', '?')}"
                        if nd.get("path") == "."
                        else f"{nd.get('path', '?')}:{nd.get('type', '?')}"
                    )
                    if shown_tree > 0 and tree_chars + len(part) + 1 > 280:
                        break
                    tree_parts.append(part)
                    tree_chars += len(part) + (1 if shown_tree > 0 else 0)
                    shown_tree += 1
                if len(tree_source) > shown_tree:
                    tree_parts.append(f"...(+{len(tree_source) - shown_tree})")
                info["scene_tree_paths"] = ",".join(tree_parts)
                all_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw)
                key_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw if _is_key_node_dict(nd))
                tgt_s = _select_target_nodes(rel, nodes_raw, params)
                info["nodes"] = all_s
                info["key_nodes"] = key_s
                if tgt_s:
                    info["target_nodes"] = tgt_s
                if rel == "demo_2d/main.tscn":
                    box_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == "Box"), None)
                    info["box_target"] = _format_stock_node(box_nd) if box_nd is not None else "Box:ABSENT"
                    main_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == "."), None)
                    if main_nd is not None:
                        m_sc = str(main_nd.get("script", "NONE"))
                        if len(m_sc) > 80:
                            m_sc = f"{m_sc[:36]}...{m_sc[-28:]}(len={len(m_sc)})"
                        m_vis = "true" if main_nd.get("vis", False) else "false"
                        info["main_target"] = f"{main_nd.get('name', 'Main')}:{main_nd.get('type', 'Node2D')}(parent=<root>,script={m_sc},vis={m_vis})"
                    else:
                        info["main_target"] = "Main:ABSENT"
                    alt_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == "AltMain"), None)
                    if alt_nd is not None:
                        alt_inst = str(alt_nd.get("instance", "NONE"))
                        if len(alt_inst) > 80:
                            alt_inst = f"{alt_inst[:36]}...{alt_inst[-28:]}(len={len(alt_inst)})"
                        alt_vis = "true" if alt_nd.get("vis", False) else "false"
                        info["altmain_target"] = f"AltMain:Instance(parent={alt_nd.get('parent', '.')},instance={alt_inst},vis={alt_vis})"
                    else:
                        info["altmain_target"] = "AltMain:ABSENT"
                    title_nd2 = next((nd for nd in nodes_raw if str(nd.get("path", "")) == "Title"), None)
                    if title_nd2 is not None:
                        t_sc = str(title_nd2.get("script", "NONE"))
                        if len(t_sc) > 80:
                            t_sc = f"{t_sc[:36]}...{t_sc[-28:]}(len={len(t_sc)})"
                        t_vis = "true" if title_nd2.get("vis", False) else "false"
                        t_txt_raw = title_nd2.get("text")
                        if isinstance(t_txt_raw, str):
                            t_txt_s = f"{t_txt_raw[:28]!r}...(len={len(t_txt_raw)})" if len(t_txt_raw) > 36 else repr(t_txt_raw)
                            t_txt_part = f",text={t_txt_s}"
                        else:
                            t_txt_part = ""
                        info["title_target"] = f"Title:{title_nd2.get('type', 'Label')}(parent={title_nd2.get('parent', '.')},script={t_sc},vis={t_vis}{t_txt_part})"
                    else:
                        info["title_target"] = "Title:ABSENT"
                if rel == "demo_2d/main.tscn" and params.get("dup_name"):
                    dup_path = f"Box/{params['dup_name']}"
                    dup_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == dup_path), None)
                    if dup_nd is not None:
                        info["dup_target"] = _format_stock_node(dup_nd)
                    else:
                        info["dup_target"] = f"{dup_path}:ABSENT"
                node_paths_set = {str(nd.get("path", "")) for nd in tree_source}
                if rel == "demo_2d/main.tscn" and params.get("added_node"):
                    an = params["added_node"]
                    info["added_node_present"] = an in node_paths_set
                    info["added_node_s_present"] = f"{an}_s" in node_paths_set
                    an_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == an), None)
                    if an_nd is not None:
                        info["added_node_target"] = f"{an}:{an_nd.get('type', '?')}(parent={an_nd.get('parent', '.')},vis={'true' if an_nd.get('vis', False) else 'false'})"
                    else:
                        info["added_node_target"] = f"{an}:ABSENT"
                    ans_nd = next((nd for nd in nodes_raw if str(nd.get("path", "")) == f"{an}_s"), None)
                    if ans_nd is not None:
                        info["added_node_s_target"] = f"{an}_s:{ans_nd.get('type', '?')}(parent={ans_nd.get('parent', '.')},vis={'true' if ans_nd.get('vis', False) else 'false'})"
                    else:
                        info["added_node_s_target"] = f"{an}_s:ABSENT"
                root_script = next((str(nd["script"]) for nd in nodes_raw if nd.get("path") == "." and "script" in nd), None)
                if rel == "demo_2d/main.tscn":
                    if root_script and root_script.startswith("res://") and proj_name:
                        rrel = f"{proj_name}/{root_script.removeprefix('res://')}"
                        rchk = _stock_check_gdscript(root, rrel)
                        rmeta = script_meta_cache.get(root_script) or _stock_inspect_gd_meta(
                            root, proj_name, root_script, "_on_box_mouse_entered"
                        )
                        info["main_script_syntax_ok"] = (rchk is not False) and (
                            rmeta is None or bool(rmeta.get("loaded", False))
                        )
                        info["main_script_has_box_handler"] = bool(
                            rmeta is not None and rmeta.get("sig_callable", False)
                        )
                    else:
                        info["main_script_syntax_ok"] = False
                        info["main_script_has_box_handler"] = False
                conns = stock.get("connections", [])
                conn_objs = [c for c in stock.get("conn_objs", []) if isinstance(c, dict)]
                rt_box_raw = stock.get("rt_box_conns")
                rt_box_conns = (
                    [c for c in rt_box_raw if isinstance(c, dict)]
                    if isinstance(rt_box_raw, list)
                    else None
                )
                if isinstance(conns, list) and conns:
                    info["connections"] = [str(c) for c in conns]
                if rel == "demo_2d/main.tscn":
                    info["signal_conn_ok"] = _evaluate_signal_conn_ok(
                        root, rel, conn_objs, root_script, rt_box_conns=rt_box_conns
                    )
                anims = stock.get("anims", {})
                if isinstance(anims, dict) and anims:
                    if rel == "demo_anim/anim_scene.tscn" and params.get("anim_name") and proj_name and inner_scene_rel:
                        an_name = params["anim_name"]
                        rt_anim_ok = _stock_check_anim_runtime(root, proj_name, inner_scene_rel, an_name)
                        ap_d = anims.get("AnimRoot/AnimPlayer")
                        if isinstance(ap_d, dict) and isinstance(ap_d.get(an_name), dict):
                            smp = ap_d[an_name].get("sampled")
                            if isinstance(smp, dict):
                                smp["rt_ok"] = rt_anim_ok
                    info["anim_players"] = anims
            else:
                info["scene_scripts_valid"] = False
                info["scene_loadable"] = False
                info["scene_deps_clean"] = False
                info["nodes"] = "SCENE_LOAD_FAILED"
                info["key_nodes"] = "SCENE_LOAD_FAILED"
                info["target_nodes"] = "SCENE_LOAD_FAILED"
                if rel == "demo_2d/main.tscn":
                    info["signal_conn_ok"] = False
                    if params.get("added_node"):
                        info["added_node_present"] = False
                        info["added_node_s_present"] = False
        else:
            all_s, key_s, tgt_s, conns, conn_objs = _summarize_nodes_fallback(txt, rel=rel, params=params)
            info["nodes"] = all_s
            info["key_nodes"] = key_s
            if tgt_s:
                info["target_nodes"] = tgt_s
            if conns:
                info["connections"] = conns
            if rel == "demo_2d/main.tscn":
                m_scr = re.search(r"script=(res://[^,)]+)", tgt_s.split(";")[0]) if tgt_s else None
                info["signal_conn_ok"] = _evaluate_signal_conn_ok(root, rel, conn_objs, m_scr.group(1) if m_scr else None)
                if params.get("added_node"):
                    an = params["added_node"]
                    info["added_node_present"] = f"{an}:" in tgt_s
                    info["added_node_s_present"] = f"{an}_s:" in tgt_s
            has_ap, aps = _extract_named_animations_fallback(txt)
            if has_ap:
                info["anim_players"] = aps

    if is_bus:
        stock = _stock_inspect_cua(root, rel, "bus")
        if stock is not None:
            valid = bool(stock.get("ok", False))
            active_ok = bool(stock.get("layout_is_active", False))
            info["bus_layout_valid"] = valid
            info["bus_layout_active"] = active_ok
            info["bus_active_path"] = str(stock.get("active_layout", ""))
            info["bus_layout"] = str(stock.get("bus_layout", "PROBE_ERROR")) if valid else str(
                stock.get("bus_layout", f"PROBE_ERROR({stock.get('probe_error', 'failed')})")
            )
            buses_raw = stock.get("buses", [])
            startup_raw = stock.get("startup_buses")
            res_ok = isinstance(buses_raw, list) and _evaluate_bus_target(
                [b for b in buses_raw if isinstance(b, dict)], params.get("bus_name")
            )
            startup_ok = True
            if isinstance(startup_raw, list):
                startup_ok = _evaluate_bus_target(
                    [b for b in startup_raw if isinstance(b, dict)], params.get("bus_name")
                )
            info["bus_target_ok"] = bool(valid and active_ok and res_ok and startup_ok)
        else:
            bl, bus_objs = _summarize_bus_layout_fallback(txt)
            valid = bool(bl) and not bl.startswith("INVALID")
            info["bus_layout_valid"] = valid
            info["bus_layout_active"] = True
            info["bus_layout"] = bl
            info["bus_target_ok"] = valid and _evaluate_bus_target(bus_objs, params.get("bus_name"))

    if is_shader:
        info["shader_albedo"] = _extract_shader_albedos(txt)
    if is_gd:
        info["gd_consts"] = _extract_gd_consts(txt)
        info["script_base"] = _extract_gd_base(txt)
        chk = _stock_check_gdscript(root, rel)
        if chk is not None:
            info["script_syntax_ok"] = chk
        parts = Path(rel).parts
        if len(parts) >= 2 and GOLD_BIN.is_file() and os.access(GOLD_BIN, os.X_OK):
            sres = "res://" + Path(*parts[1:]).as_posix()
            gd_meta = _stock_inspect_gd_meta(root, parts[0], sres, "_on_box_mouse_entered")
            if gd_meta is not None:
                if bool(gd_meta.get("loaded", False)) and isinstance(gd_meta.get("base"), str):
                    raw_b = str(gd_meta["base"])
                    info["script_base"] = f"INDIRECT({raw_b})" if bool(gd_meta.get("has_base_script", False)) else raw_b
                info["script_constructible"] = bool(gd_meta.get("loaded", False)) and bool(
                    gd_meta.get("init_zero_arg", False)
                )
                info["has_box_handler"] = bool(gd_meta.get("sig_callable", False))
            else:
                info["script_constructible"] = False
                info["has_box_handler"] = False
        else:
            stripped_gd = "\n".join(ln for ind, ln in _strip_gd_comments_and_triples(txt) if not ind)
            info["has_box_handler"] = bool(_GD_BOX_HANDLER_RE.search(stripped_gd))
    return info


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: /cua/bin/inspect <relative-path>")
        return 2
    raw_rel = sys.argv[1]
    if not raw_rel or raw_rel.startswith("/") or ".." in Path(raw_rel).parts:
        rel = raw_rel
    else:
        norm_rel = posixpath.normpath(raw_rel)
        rel = "" if norm_rel == "." else norm_rel
    params = _load_params()

    # Dedicated safe binary PCK validator (never dumps raw binary bytes)
    if rel.endswith(".pck"):
        print(f"FILE: {rel}")
        r_exists = _check_file_exists(REF_ROOT, rel)
        s_exists = _check_file_exists(SUB_ROOT, rel)
        if r_exists is not None:
            print(f"FILE_EXISTS_REF: {r_exists}")
        if s_exists is not None:
            print(f"FILE_EXISTS_SUB: {s_exists}")
        r_pck = _inspect_pck_side(REF_ROOT, rel, params)
        s_pck = _inspect_pck_side(SUB_ROOT, rel, params)
        if "error" in r_pck:
            print(f"REF_ERROR: {r_pck['error']}")
        if "error" in s_pck:
            print(f"SUB_ERROR: {s_pck['error']}")
        if "raw_sha256" in r_pck:
            print(f"RAW_SHA256_REF: {r_pck['raw_sha256']}")
        if "raw_sha256" in s_pck:
            print(f"RAW_SHA256_SUB: {s_pck['raw_sha256']}")
        print(f"PCK_VALID_REF: {r_pck.get('pck_valid', False)}")
        print(f"PCK_VALID_SUB: {s_pck.get('pck_valid', False)}")
        print(f"PCK_LAUNCH_OK_REF: {r_pck.get('pck_launch_ok', False)}")
        print(f"PCK_LAUNCH_OK_SUB: {s_pck.get('pck_launch_ok', False)}")
        print(f"PCK_SCORE_EXACT_REF: {r_pck.get('pck_score_exact', False)}")
        print(f"PCK_SCORE_EXACT_SUB: {s_pck.get('pck_score_exact', False)}")
        if "pck_score_candidate_count" in r_pck:
            print(f"PCK_SCORE_CANDIDATE_COUNT_REF: {r_pck['pck_score_candidate_count']}")
        if "pck_score_candidate_count" in s_pck:
            print(f"PCK_SCORE_CANDIDATE_COUNT_SUB: {s_pck['pck_score_candidate_count']}")
        print(f"PCK_SCENE_OK_REF: {r_pck.get('pck_scene_ok', False)}")
        print(f"PCK_SCENE_OK_SUB: {s_pck.get('pck_scene_ok', False)}")
        if "pck_launch_err" in r_pck:
            print(f"PCK_LAUNCH_ERR_REF: {r_pck['pck_launch_err']}")
        if "pck_launch_err" in s_pck:
            print(f"PCK_LAUNCH_ERR_SUB: {s_pck['pck_launch_err']}")
        if "pck_stdout" in r_pck:
            print(f"PCK_STDOUT_REF: {r_pck['pck_stdout']}")
        if "pck_stdout" in s_pck:
            print(f"PCK_STDOUT_SUB: {s_pck['pck_stdout']}")
        return 0

    target_bytes = _expected_target_bytes(rel, params)
    ref_exists = _check_file_exists(REF_ROOT, rel)
    sub_exists = _check_file_exists(SUB_ROOT, rel)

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
    if ref_exists is not None:
        print(f"FILE_EXISTS_REF: {ref_exists}")
    if sub_exists is not None:
        print(f"FILE_EXISTS_SUB: {sub_exists}")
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

    # === 1. FIXED-SIZE VERDICTS FIRST (never hidden by variable-length inventories or previews) ===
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
        def _fmt_pname(v: object) -> str:
            s = str(v)
            return f"{s[:48]}...(len={len(s)})" if len(s) > 80 else s

        # Compact Play verdicts FIRST before variable-length PROJECT_NAME so long names never clip Play evidence
        if "config_valid" in ref_info:
            print(f"PROJECT_CONFIG_VALID_REF: {ref_info['config_valid']}")
            print(f"OVERRIDE_CFG_REF: {ref_info['override_cfg']}")
            print(f"OVERRIDE_SHA256_REF: {ref_info.get('override_sha256', 'NONE')}")
            print(f"MAIN_SCENE_RESOLVED_REF: {ref_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_REF: {ref_info['main_scene_loadable']}")
            if "project_name_matches_target" in ref_info:
                print(f"PROJECT_NAME_MATCHES_TARGET_REF: {ref_info['project_name_matches_target']}")
            print(f"PROJECT_NAME_REF: {_fmt_pname(ref_info['project_name'])}")
        if "config_valid" in sub_info:
            print(f"PROJECT_CONFIG_VALID_SUB: {sub_info['config_valid']}")
            print(f"OVERRIDE_CFG_SUB: {sub_info['override_cfg']}")
            print(f"OVERRIDE_SHA256_SUB: {sub_info.get('override_sha256', 'NONE')}")
            print(f"MAIN_SCENE_RESOLVED_SUB: {sub_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_SUB: {sub_info['main_scene_loadable']}")
            if "project_name_matches_target" in sub_info:
                print(f"PROJECT_NAME_MATCHES_TARGET_SUB: {sub_info['project_name_matches_target']}")
            print(f"PROJECT_NAME_SUB: {_fmt_pname(sub_info['project_name'])}")

    if "export_presets_valid" in ref_info:
        print(f"EXPORT_PRESETS_VALID_REF: {ref_info['export_presets_valid']}")
        print(f"EXPORT_LINUX_PRESET_REF: {ref_info['export_linux_preset']}")
    if "export_presets_valid" in sub_info:
        print(f"EXPORT_PRESETS_VALID_SUB: {sub_info['export_presets_valid']}")
        print(f"EXPORT_LINUX_PRESET_SUB: {sub_info['export_linux_preset']}")

    if "import_valid" in ref_info:
        if "import_probe_ok" in ref_info:
            print(f"IMPORT_PROBE_OK_REF: {ref_info['import_probe_ok']}")
        print(f"IMPORT_VALID_REF: {ref_info['import_valid']}")
        if "import_importer" in ref_info:
            print(f"IMPORT_IMPORTER_REF: {ref_info['import_importer']}")
        print(f"IMPORT_MIPMAPS_PARAM_REF: {ref_info['import_mipmaps_param']}")
        if "import_product_loadable" in ref_info:
            print(f"IMPORT_PRODUCT_LOADABLE_REF: {ref_info['import_product_loadable']}")
            if "import_product_is_ctex" in ref_info:
                print(f"IMPORT_PRODUCT_IS_CTEX_REF: {ref_info['import_product_is_ctex']}")
            print(f"IMPORT_PRODUCT_MIPMAPS_REF: {ref_info['import_product_mipmaps']}")
            print(f"IMPORT_PRODUCT_CONTENT_OK_REF: {ref_info.get('import_product_content_ok', False)}")
            if "import_product_sha256" in ref_info:
                print(f"IMPORT_PRODUCT_SHA256_REF: {ref_info['import_product_sha256']}")
    if "import_valid" in sub_info:
        if "import_probe_ok" in sub_info:
            print(f"IMPORT_PROBE_OK_SUB: {sub_info['import_probe_ok']}")
        print(f"IMPORT_VALID_SUB: {sub_info['import_valid']}")
        if "import_importer" in sub_info:
            print(f"IMPORT_IMPORTER_SUB: {sub_info['import_importer']}")
        print(f"IMPORT_MIPMAPS_PARAM_SUB: {sub_info['import_mipmaps_param']}")
        if "import_product_loadable" in sub_info:
            print(f"IMPORT_PRODUCT_LOADABLE_SUB: {sub_info['import_product_loadable']}")
            if "import_product_is_ctex" in sub_info:
                print(f"IMPORT_PRODUCT_IS_CTEX_SUB: {sub_info['import_product_is_ctex']}")
            print(f"IMPORT_PRODUCT_MIPMAPS_SUB: {sub_info['import_product_mipmaps']}")
            print(f"IMPORT_PRODUCT_CONTENT_OK_SUB: {sub_info.get('import_product_content_ok', False)}")
            if "import_product_sha256" in sub_info:
                print(f"IMPORT_PRODUCT_SHA256_SUB: {sub_info['import_product_sha256']}")

    if "scene_loadable" in ref_info:
        print(f"SCENE_LOADABLE_REF: {ref_info['scene_loadable']}")
        if "scene_deps_clean" in ref_info:
            print(f"SCENE_DEPS_CLEAN_REF: {ref_info['scene_deps_clean']}")
        if "scene_scripts_valid" in ref_info:
            print(f"SCENE_SCRIPTS_VALID_REF: {ref_info['scene_scripts_valid']}")
        if "title_script_bind_ok" in ref_info:
            print(f"TITLE_SCRIPT_BIND_OK_REF: {ref_info['title_script_bind_ok']}")
        if "box_target" in ref_info:
            print(f"BOX_TARGET_REF: {ref_info['box_target']}")
        if "title_target" in ref_info:
            print(f"TITLE_TARGET_REF: {ref_info['title_target']}")
        if "main_target" in ref_info:
            print(f"MAIN_TARGET_REF: {ref_info['main_target']}")
        if "added_node_target" in ref_info:
            print(f"ADDED_NODE_TARGET_REF: {ref_info['added_node_target']}")
        if "added_node_s_target" in ref_info:
            print(f"ADDED_NODE_S_TARGET_REF: {ref_info['added_node_s_target']}")
        if "altmain_target" in ref_info:
            print(f"ALTMAIN_TARGET_REF: {ref_info['altmain_target']}")
    if "scene_loadable" in sub_info:
        print(f"SCENE_LOADABLE_SUB: {sub_info['scene_loadable']}")
        if "scene_deps_clean" in sub_info:
            print(f"SCENE_DEPS_CLEAN_SUB: {sub_info['scene_deps_clean']}")
        if "scene_scripts_valid" in sub_info:
            print(f"SCENE_SCRIPTS_VALID_SUB: {sub_info['scene_scripts_valid']}")
        if "title_script_bind_ok" in sub_info:
            print(f"TITLE_SCRIPT_BIND_OK_SUB: {sub_info['title_script_bind_ok']}")
        if "box_target" in sub_info:
            print(f"BOX_TARGET_SUB: {sub_info['box_target']}")
        if "title_target" in sub_info:
            print(f"TITLE_TARGET_SUB: {sub_info['title_target']}")
        if "main_target" in sub_info:
            print(f"MAIN_TARGET_SUB: {sub_info['main_target']}")
        if "added_node_target" in sub_info:
            print(f"ADDED_NODE_TARGET_SUB: {sub_info['added_node_target']}")
        if "added_node_s_target" in sub_info:
            print(f"ADDED_NODE_S_TARGET_SUB: {sub_info['added_node_s_target']}")
        if "altmain_target" in sub_info:
            print(f"ALTMAIN_TARGET_SUB: {sub_info['altmain_target']}")
        if "dup_target" in sub_info:
            print(f"DUP_TARGET_SUB: {sub_info['dup_target']}")
    if "scene_tree_paths" in ref_info:
        print(f"SCENE_TREE_PATHS_REF: {ref_info['scene_tree_paths']}")
    if "scene_tree_paths" in sub_info:
        print(f"SCENE_TREE_PATHS_SUB: {sub_info['scene_tree_paths']}")

    if "added_node_present" in ref_info:
        print(f"ADDED_NODE_PRESENT_REF: {ref_info['added_node_present']}")
        print(f"ADDED_NODE_S_PRESENT_REF: {ref_info['added_node_s_present']}")
    if "added_node_present" in sub_info:
        print(f"ADDED_NODE_PRESENT_SUB: {sub_info['added_node_present']}")
        print(f"ADDED_NODE_S_PRESENT_SUB: {sub_info['added_node_s_present']}")

    if "main_script_syntax_ok" in ref_info:
        print(f"MAIN_SCRIPT_SYNTAX_OK_REF: {ref_info['main_script_syntax_ok']}")
        print(f"MAIN_SCRIPT_HAS_BOX_HANDLER_REF: {ref_info['main_script_has_box_handler']}")
    if "main_script_syntax_ok" in sub_info:
        print(f"MAIN_SCRIPT_SYNTAX_OK_SUB: {sub_info['main_script_syntax_ok']}")
        print(f"MAIN_SCRIPT_HAS_BOX_HANDLER_SUB: {sub_info['main_script_has_box_handler']}")

    if "signal_conn_ok" in ref_info:
        print(f"SIGNAL_CONN_OK_REF: {ref_info['signal_conn_ok']}")
    if "signal_conn_ok" in sub_info:
        print(f"SIGNAL_CONN_OK_SUB: {sub_info['signal_conn_ok']}")

    # Fixed-size animation verdicts BEFORE ALL variable-length lists (including CONNECTIONS)
    anim_rs: str | None = None
    anim_ss: str | None = None
    if "anim_players" in ref_info or "anim_players" in sub_info or rel == "demo_anim/anim_scene.tscn":
        raps = ref_info.get("anim_players", {})
        saps = sub_info.get("anim_players", {})
        assert isinstance(raps, dict) and isinstance(saps, dict)
        anim_name = params.get("anim_name")
        anim_rs, rlen2, rk15 = _evaluate_anim_target(raps, anim_name) if "anim_players" in ref_info else (None, False, False)
        anim_ss, slen2, sk15 = _evaluate_anim_target(saps, anim_name) if "anim_players" in sub_info else (None, False, False)
        if anim_rs is not None or (rel == "demo_anim/anim_scene.tscn" and ref_info):
            print(f"ANIM_TARGET_LEN_EXACT_2_REF: {rlen2}")
            print(f"ANIM_TARGET_KEY_1_5_REF: {rk15}")
        if anim_ss is not None or (rel == "demo_anim/anim_scene.tscn" and sub_info):
            print(f"ANIM_TARGET_LEN_EXACT_2_SUB: {slen2}")
            print(f"ANIM_TARGET_KEY_1_5_SUB: {sk15}")
        if "anim_players" in ref_info and "anim_players" in sub_info:
            print(f"ANIM_LENGTH_EXACT_MATCH: {_anim_players_equal(raps, saps)}")

    # Strictly bounded exact-path target summary BEFORE variable-length lists
    if "target_nodes" in ref_info:
        print(f"TARGET_NODES_REF: {ref_info['target_nodes']}")
    if "target_nodes" in sub_info:
        print(f"TARGET_NODES_SUB: {sub_info['target_nodes']}")

    if anim_rs is not None:
        print(f"ANIM_TARGET_REF: {anim_rs}")
    if anim_ss is not None:
        print(f"ANIM_TARGET_SUB: {anim_ss}")

    # Fixed-size AudioBusLayout verdicts FIRST before variable-length BUS_LAYOUT strings
    if "bus_layout" in ref_info or "bus_layout" in sub_info:
        if "bus_layout" in ref_info:
            print(f"BUS_LAYOUT_VALID_REF: {ref_info.get('bus_layout_valid', False)}")
            print(f"BUS_LAYOUT_ACTIVE_REF: {ref_info.get('bus_layout_active', False)}")
            print(f"BUS_TARGET_OK_REF: {ref_info.get('bus_target_ok', False)}")
        if "bus_layout" in sub_info:
            print(f"BUS_LAYOUT_VALID_SUB: {sub_info.get('bus_layout_valid', False)}")
            print(f"BUS_LAYOUT_ACTIVE_SUB: {sub_info.get('bus_layout_active', False)}")
            print(f"BUS_TARGET_OK_SUB: {sub_info.get('bus_target_ok', False)}")
        if "bus_layout" in ref_info and "bus_layout" in sub_info:
            rbl = str(ref_info["bus_layout"])
            sbl = str(sub_info["bus_layout"])
            bl_ok = (
                bool(ref_info.get("bus_layout_valid"))
                and bool(sub_info.get("bus_layout_valid"))
                and bool(ref_info.get("bus_layout_active", False))
                and bool(sub_info.get("bus_layout_active", False))
                and bool(rbl)
                and not rbl.startswith(("INVALID", "PROBE_ERROR"))
                and rbl == sbl
            )
            print(f"BUS_LAYOUT_MATCH: {bl_ok}")
        if "bus_layout" in ref_info:
            print(f"BUS_LAYOUT_REF: {ref_info['bus_layout']}")
        if "bus_layout" in sub_info:
            print(f"BUS_LAYOUT_SUB: {sub_info['bus_layout']}")

    if "shader_albedo" in ref_info:
        print(f"SHADER_ALBEDO_REF: {ref_info['shader_albedo']}")
    if "shader_albedo" in sub_info:
        print(f"SHADER_ALBEDO_SUB: {sub_info['shader_albedo']}")

    if "script_syntax_ok" in ref_info:
        print(f"SCRIPT_SYNTAX_OK_REF: {ref_info['script_syntax_ok']}")
    if "script_syntax_ok" in sub_info:
        print(f"SCRIPT_SYNTAX_OK_SUB: {sub_info['script_syntax_ok']}")
    if "script_constructible" in ref_info:
        print(f"SCRIPT_CONSTRUCTIBLE_REF: {ref_info['script_constructible']}")
    if "script_constructible" in sub_info:
        print(f"SCRIPT_CONSTRUCTIBLE_SUB: {sub_info['script_constructible']}")
    if "script_base" in ref_info:
        print(f"SCRIPT_BASE_REF: {ref_info['script_base']}")
    if "script_base" in sub_info:
        print(f"SCRIPT_BASE_SUB: {sub_info['script_base']}")
    if "has_box_handler" in ref_info:
        print(f"GD_HAS_BOX_HANDLER_REF: {ref_info['has_box_handler']}")
    if "has_box_handler" in sub_info:
        print(f"GD_HAS_BOX_HANDLER_SUB: {sub_info['has_box_handler']}")
    if "gd_consts" in ref_info:
        print(f"GD_CONSTS_REF: {ref_info['gd_consts']}")
    if "gd_consts" in sub_info:
        print(f"GD_CONSTS_SUB: {sub_info['gd_consts']}")

    # === 2. VARIABLE-LENGTH INVENTORIES AFTER ALL BOUNDED VERDICTS ===
    if "connections" in ref_info:
        print(f"CONNECTIONS_REF: {ref_info['connections']}")
    if "connections" in sub_info:
        print(f"CONNECTIONS_SUB: {sub_info['connections']}")

    if "anim_players" in ref_info:
        raps = ref_info["anim_players"]
        assert isinstance(raps, dict)
        print(f"ANIM_MAP_REF: {_format_anim_summary(raps)}")
    if "anim_players" in sub_info:
        saps = sub_info["anim_players"]
        assert isinstance(saps, dict)
        print(f"ANIM_MAP_SUB: {_format_anim_summary(saps)}")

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
    elif sub_txt is not None:
        print("--- SUBMISSION ---")
        print(sub_txt[:1600])
        if len(sub_txt) > 1600:
            print(f"[truncated: shown 1600 of {len(sub_txt)} chars]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
