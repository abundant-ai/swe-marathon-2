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
var _pending_conns: Array = []
var _pending_conn_objs: Array = []
var _frames: int = 0
var _done: bool = false

func _eff_canvas_alpha(ci: CanvasItem) -> float:
	var a: float = ci.self_modulate.a
	var cur: Node = ci
	while cur != null:
		if cur is CanvasItem:
			a *= cur.modulate.a
		cur = cur.get_parent()
	return a

func _is_clipped_by_ancestor(ctrl: Control) -> bool:
	var rect := ctrl.get_global_rect()
	var cur: Node = ctrl.get_parent()
	while cur != null:
		if cur is Control and cur.clip_contents:
			var arect: Rect2 = cur.get_global_rect()
			if not arect.intersects(rect):
				return true
		cur = cur.get_parent()
	return false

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
	if n != root_n and n.scene_file_path != "":
		item["instance"] = n.scene_file_path
	var scr = n.get_script()
	if scr is Script and scr.resource_path != "":
		item["script"] = scr.resource_path
	if n is CanvasItem:
		item["vis"] = n.is_visible_in_tree()
		item["vlayer"] = n.visibility_layer
		item["clipc"] = int(n.clip_children)
		var ea = _eff_canvas_alpha(n)
		if n is ColorRect:
			item["color"] = [n.color.r, n.color.g, n.color.b, n.color.a]
			item["eff_alpha"] = ea * n.color.a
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
		item["vchars"] = n.visible_characters
		item["vratio"] = n.visible_ratio
	if n is MeshInstance3D:
		item["layers"] = n.layers
		item["has_mesh"] = (n.mesh != null)
		if n.mesh is PlaneMesh:
			item["psize"] = [n.mesh.size.x, n.mesh.size.y]
		elif n.mesh is BoxMesh:
			item["bsize"] = [n.mesh.size.x, n.mesh.size.y, n.mesh.size.z]
		var smat = null
		if n.mesh != null and n.mesh.get_surface_count() > 0:
			smat = n.get_active_material(0)
		elif n.material_override != null:
			smat = n.material_override
		if smat is ShaderMaterial and smat.shader != null and smat.shader.resource_path != "":
			item["shader"] = smat.shader.resource_path
		else:
			item["shader"] = "NONE"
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
		item["cbasis"] = [xf.x.x, xf.x.y, xf.y.x, xf.y.y]
		if _is_clipped_by_ancestor(n):
			item["clipped"] = true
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
				for ki in range(a.track_get_key_count(ti)):
					ttimes.append(a.track_get_key_time(ti, ki))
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
				n.seek(1.0, true)
				var p1: Vector2 = direct_mover.position
				n.seek(1.5, true)
				var p15: Vector2 = direct_mover.position
				direct_mover.position = saved_pos
				sampled = {"p1": [p1.x, p1.y], "p15": [p15.x, p15.y]}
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
			resolved = ResourceUID.get_id_path(uid_id)
		else:
			resolved = "UNRESOLVED(%s)" % ms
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
		var raw_ver = cf.get_value("", "config_version", null) if err == OK else null
		var ver_ok = (typeof(raw_ver) == TYPE_INT and raw_ver == 5)
		var ov_present = FileAccess.file_exists("res://override.cfg")
		var bin_present = FileAccess.file_exists("res://project.binary")
		var ov_valid = true
		if ov_present:
			var ocf = ConfigFile.new()
			ov_valid = (ocf.load("res://override.cfg") == OK)
		var feat_override = false
		if err == OK:
			for sec in cf.get_sections():
				for k in cf.get_section_keys(sec):
					var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
					if full_k.begins_with("application/config/name.") or full_k.begins_with("application/run/main_scene."):
						feat_override = true
		var any_override = ov_present or bin_present or feat_override
		res_out["override_cfg"] = any_override
		res_out["config_valid"] = (err == OK) and ver_ok and ov_valid
		res_out["ok"] = (err == OK) and ver_ok and ov_valid
		if err == OK and ov_valid:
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
		var bcf = ConfigFile.new()
		var has_explicit_bus = false
		if bcf.load("res://project.godot") == OK:
			for sec in bcf.get_sections():
				for k in bcf.get_section_keys(sec):
					var full_k = ("%s/%s" % [str(sec), str(k)]) if str(sec) != "" else str(k)
					if full_k == "audio/buses/default_bus_layout" or full_k.begins_with("audio/buses/default_bus_layout."):
						has_explicit_bus = true
		var eff_bus_path = str(ProjectSettings.get_setting_with_override("audio/buses/default_bus_layout"))
		var expected_path = ("res://" + rel).simplify_path()
		var eff_norm = eff_bus_path.simplify_path() if eff_bus_path != "" else ""
		var layout_is_active = (eff_norm == expected_path) or (eff_bus_path == "" and (not has_explicit_bus) and expected_path == "res://default_bus_layout.tres")
		res_out["active_layout"] = eff_norm if eff_norm != "" else ("EMPTY_EXPLICIT" if has_explicit_bus else "res://default_bus_layout.tres")
		res_out["layout_is_active"] = layout_is_active
		# Capture AudioServer startup state BEFORE calling set_bus_layout()
		var startup_buses := []
		for sbi in range(AudioServer.bus_count):
			var sbname = str(AudioServer.get_bus_name(sbi))
			var sbypass = AudioServer.is_bus_bypassing_effects(sbi)
			var seff_objs := []
			for sei in range(AudioServer.get_bus_effect_count(sbi)):
				var sef = AudioServer.get_bus_effect(sbi, sei)
				var sec = sef.get_class() if sef != null else "NULL"
				var sen = AudioServer.is_bus_effect_enabled(sbi, sei)
				seff_objs.append({"idx": sei, "class": sec, "enabled": sen})
			startup_buses.append({"idx": sbi, "name": sbname, "bypass": sbypass, "effects": seff_objs})
		res_out["startup_buses"] = startup_buses
		var r = ResourceLoader.load(expected_path, "", ResourceLoader.CACHE_MODE_IGNORE)
		if r is AudioBusLayout:
			AudioServer.set_bus_layout(r)
			res_out["ok"] = true
			var parts: Array[String] = []
			var buses := []
			for bi in range(AudioServer.bus_count):
				var bname = str(AudioServer.get_bus_name(bi))
				var bypass = AudioServer.is_bus_bypassing_effects(bi)
				var effs: Array[String] = []
				var eff_objs := []
				for ei in range(AudioServer.get_bus_effect_count(bi)):
					var ef = AudioServer.get_bus_effect(bi, ei)
					var ec = ef.get_class() if ef != null else "NULL"
					var en = AudioServer.is_bus_effect_enabled(bi, ei)
					effs.append("eff%d:%s(enabled=%s)" % [ei, ec, "true" if en else "false"])
					eff_objs.append({"idx": ei, "class": ec, "enabled": en})
				buses.append({"idx": bi, "name": bname, "bypass": bypass, "effects": eff_objs})
				if bi == 0 and bname == "Master" and (not bypass) and effs.is_empty():
					continue
				parts.append("%d:%s(bypass=%s)[%s]" % [bi, bname, "true" if bypass else "false", ",".join(effs)])
			res_out["bus_layout"] = "; ".join(parts)
			res_out["buses"] = buses
		else:
			res_out["ok"] = false
			res_out["bus_layout"] = "INVALID_ROOT(%s)" % (r.get_class() if r != null else "null")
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
		var cf = ConfigFile.new()
		var err = cf.load("res://" + rel)
		res_out["ok"] = (err == OK)
		if err == OK:
			var mip_param = cf.get_value("params", "mipmaps/generate", null)
			var rpath = str(cf.get_value("remap", "path", ""))
			res_out["mipmaps_param"] = (mip_param is bool and mip_param)
			res_out["mipmaps_param_typed"] = (mip_param is bool)
			res_out["remap_path"] = rpath
			var prod_ok = false
			var prod_mips = false
			var content_ok = false
			var source_path = "res://" + rel.trim_suffix(".import")
			if FileAccess.file_exists(source_path):
				var tr = ResourceLoader.load(source_path, "", ResourceLoader.CACHE_MODE_IGNORE)
				if tr is Texture2D:
					var img = tr.get_image()
					if img != null and img.get_width() > 0 and img.get_height() > 0:
						prod_ok = true
						prod_mips = img.has_mipmaps()
						var cmp_img: Image = img.duplicate()
						if cmp_img.is_compressed():
							cmp_img.decompress()
						var ref_src_path = ProjectSettings.globalize_path("res://_cua_seed_source.png")
						if not FileAccess.file_exists("res://_cua_seed_source.png"):
							ref_src_path = ProjectSettings.globalize_path(source_path)
						var src_img = Image.load_from_file(ref_src_path)
						if src_img != null and cmp_img.get_width() == src_img.get_width() and cmp_img.get_height() == src_img.get_height():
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
									var m_sz = cmp_img.get_mipmap_byte_size(lv)
									if m_off < 0 or m_sz <= 0 or m_off + m_sz > raw_bytes.size():
										all_lv_ok = false
										break
									lv_img = Image.create_from_data(mw, mh, false, fmt, raw_bytes.slice(m_off, m_off + m_sz))
								if lv_img == null or lv_img.get_width() != mw or lv_img.get_height() != mh:
									all_lv_ok = false
									break
								var tot_err := 0.0
								var max_err := 0.0
								for py in range(mh):
									for px in range(mw):
										var c1 = lv_img.get_pixel(px, py)
										var c2 = src_img.get_pixel(px, py) if lv == 0 else ref_col
										var derr = maxf(maxf(absf(c1.r - c2.r), absf(c1.g - c2.g)), maxf(absf(c1.b - c2.b), absf(c1.a - c2.a)))
										max_err = maxf(max_err, derr)
										tot_err += absf(c1.r - c2.r) + absf(c1.g - c2.g) + absf(c1.b - c2.b) + absf(c1.a - c2.a)
								var mean_err = tot_err / float(mw * mh * 4)
								if mean_err > 0.02 or max_err > 0.04:
									all_lv_ok = false
									break
							content_ok = all_lv_ok
			res_out["product_loadable"] = prod_ok
			res_out["product_mipmaps"] = prod_mips
			res_out["product_content_ok"] = content_ok
		print("CUA_JSON:" + JSON.stringify(res_out))
		_done = true
		quit(0)
	elif kind == "tscn":
		var ps = ResourceLoader.load("res://" + rel, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
		if ps is PackedScene:
			var st: SceneState = ps.get_state()
			var conns := []
			var conn_objs := []
			for ci in range(st.get_connection_count()):
				var src_p = str(st.get_connection_source(ci))
				var sig_n = str(st.get_connection_signal(ci))
				var tgt_p = str(st.get_connection_target(ci))
				var met_n = str(st.get_connection_method(ci))
				var binds = st.get_connection_binds(ci)
				var unbinds = st.get_connection_unbinds(ci)
				var cflags = st.get_connection_flags(ci)
				conns.append("%s.%s->%s:%s" % [src_p, sig_n, tgt_p, met_n])
				conn_objs.append({
					"source": src_p,
					"signal": sig_n,
					"target": tgt_p,
					"method": met_n,
					"binds_count": binds.size(),
					"unbinds": unbinds,
					"flags": cflags,
				})
			conns.sort()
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
				root.add_child(inst)
				_pending_inst = inst
				_pending_conns = conns
				_pending_conn_objs = conn_objs
				inst.set_meta("_cua_script_bind_ok", script_bind_ok)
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
		var res_out := {
			"ok": true,
			"script_bind_ok": bool(_pending_inst.get_meta("_cua_script_bind_ok", true)),
			"nodes": nodes,
			"anims": anims,
			"connections": _pending_conns,
			"conn_objs": _pending_conn_objs,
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
	var scr = ResourceLoader.load(script_path, "Script", ResourceLoader.CACHE_MODE_IGNORE)
	var ok = false
	if scr is Script and scr.can_instantiate():
		var base_t = scr.get_instance_base_type()
		var base_ok = (base_t == "Node2D" or ClassDB.is_parent_class("Node2D", base_t))
		var init_ok = true
		var method_ok = false
		for m in scr.get_script_method_list():
			var mname = str(m.get("name", ""))
			var margs = m.get("args", [])
			var mdefs = m.get("default_args", [])
			var min_req = margs.size() - mdefs.size()
			if mname == "_init":
				if min_req > 0:
					init_ok = false
			elif mname == method_name:
				if min_req <= 0:
					method_ok = true
		ok = base_ok and init_ok and method_ok
	print("SIG_CALLABLE:" + ("true" if ok else "false"))
	quit(0)
'''

_CUA_CHECK_PCK_SCENE_GD = r'''extends SceneTree

var _pending: Node = null
var _want_title: String = ""
var _frames: int = 0
var _done: bool = false

func _eff_alpha(ci: CanvasItem) -> float:
	var a: float = ci.self_modulate.a
	var cur: Node = ci
	while cur != null:
		if cur is CanvasItem:
			a *= cur.modulate.a
		cur = cur.get_parent()
	return a

func _initialize() -> void:
	var args = OS.get_cmdline_user_args()
	if args.size() < 1:
		print("PCK_SCENE_OK:false")
		_done = true
		quit(2)
		return
	_want_title = args[0]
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
	if resolved.begins_with("res://") and ResourceLoader.exists(resolved):
		var ps = ResourceLoader.load(resolved, "PackedScene", ResourceLoader.CACHE_MODE_IGNORE)
		if ps is PackedScene:
			var inst = ps.instantiate()
			if inst != null:
				root.add_child(inst)
				_pending = inst
				return
	print("PCK_SCENE_OK:false")
	_done = true
	quit(0)

func _process(_delta: float) -> bool:
	if _done:
		return true
	if _pending != null:
		_frames += 1
		if _frames < 2:
			return false
		var ok := false
		var box = _pending.get_node_or_null("Box")
		var title = _pending.get_node_or_null("Title")
		if box is ColorRect and title is Label:
			var box_a = _eff_alpha(box) * box.color.a
			var fa: float = title.get_theme_color("font_color").a
			if title.label_settings != null:
				fa = title.label_settings.font_color.a
			var title_a = _eff_alpha(title) * fa
			var vp_w = float(ProjectSettings.get_setting_with_override("display/window/size/viewport_width"))
			var vp_h = float(ProjectSettings.get_setting_with_override("display/window/size/viewport_height"))
			if vp_w <= 0.0:
				vp_w = 1152.0
			if vp_h <= 0.0:
				vp_h = 648.0
			var vp_rect := Rect2(Vector2.ZERO, Vector2(vp_w, vp_h))
			var bxf: Transform2D = box.get_global_transform_with_canvas()
			var brect := Rect2(bxf * Vector2.ZERO, Vector2.ZERO).expand(bxf * Vector2(box.size.x, 0.0)).expand(bxf * Vector2(0.0, box.size.y)).expand(bxf * box.size)
			var txf: Transform2D = title.get_global_transform_with_canvas()
			var trect := Rect2(txf * Vector2.ZERO, Vector2.ZERO).expand(txf * Vector2(title.size.x, 0.0)).expand(txf * Vector2(0.0, title.size.y)).expand(txf * title.size)
			var box_in_vp = vp_rect.intersects(brect)
			var title_in_vp = vp_rect.intersects(trect)
			var title_chars_ok = (title.visible_characters == -1 or title.visible_characters >= title.text.length()) and title.visible_ratio >= 1.0
			if (
				box.is_visible_in_tree()
				and box.visibility_layer != 0
				and int(box.clip_children) == 0
				and box_a > 0.5
				and box.size.x > 0.0
				and box.size.y > 0.0
				and box_in_vp
				and title.is_visible_in_tree()
				and title.visibility_layer != 0
				and title_a > 0.5
				and title_chars_ok
				and title_in_vp
				and title.text == _want_title
			):
				ok = true
		root.remove_child(_pending)
		_pending.free()
		_pending = null
		print("PCK_SCENE_OK:" + ("true" if ok else "false"))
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


def _extract_gd_base(gd_txt: str) -> str:
    """Extract outer (column-0 unindented) GDScript `extends <Base>`, handling BOM, annotations, class_name, comments, continuations, and inner classes."""
    for is_indented, line in _strip_gd_comments_and_triples(gd_txt):
        if is_indented:
            continue
        cleaned = line.strip()
        if not cleaned:
            continue
        # Strip leading top-level annotations (@tool, @icon("..."), etc.) and optional class_name <Ident>
        rest = cleaned
        while rest.startswith("@"):
            m_ann = re.match(r'^@[^\W\d]\w*(?:\s*\([^)]*\))?\s*', rest)
            if not m_ann:
                break
            rest = rest[m_ann.end() :]
        m_cn = re.match(r"^class_name\s+[^\W\d]\w*\s*", rest)
        if m_cn:
            rest = rest[m_cn.end() :]
        m = re.match(r'^extends\s+(?:"([^"]+)"|\'([^\']+)\'|([^\W\d][\w.]*))', rest)
        if m:
            return m.group(1) or m.group(2) or m.group(3)
    return "RefCounted"


def _write_global_class_cache(proj: Path) -> None:
    """Statically build .godot/global_script_class_cache.cfg from copied .gd files without executing user code."""
    entries: list[str] = []
    for gd_path in sorted(proj.rglob("*.gd")):
        if gd_path.is_symlink() or not gd_path.is_file():
            continue
        if ".godot" in gd_path.relative_to(proj).parts:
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
            s = line.strip()
            if s.startswith("@tool") and (len(s) == 5 or s[5].isspace()):
                is_tool = True
            m_cn = _GD_CLASS_NAME_RE.search(s)
            if m_cn and s.startswith(("class_name ", "@")):
                cls_name = m_cn.group(1)
                break
        if not cls_name:
            continue
        base_cls = _extract_gd_base(txt)
        res_path = "res://" + gd_path.relative_to(proj).as_posix()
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
        (cache_dir / "global_script_class_cache.cfg").write_text(
            "list=[" + ", ".join(entries) + "]\n", encoding="utf-8"
        )


def _copy_project_for_stock(
    src_proj: Path, dst_proj: Path, *, neutralize_gd: bool = True, include_dot_godot: bool = False
) -> None:
    """Copy regular files without following symlinks, optionally neutralizing .gd scripts for scene loads."""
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
            if neutralize_gd and sp.suffix.lower() == ".gd":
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
        _copy_project_for_stock(src_proj, proj, neutralize_gd=True, include_dot_godot=(kind == "import_cfg"))
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaInsp"\n')
        if kind == "project":
            try:
                pg_txt = (proj / "project.godot").read_text(encoding="utf-8", errors="replace")
            except OSError:
                pg_txt = ""
            if "uid://" in pg_txt:
                grade._run_stock_isolated(
                    GOLD_BIN,
                    ["--headless", "--path", str(proj), "--editor", "--import"],
                    tmp_root=tmp,
                    cwd=proj,
                    home=home,
                    timeout=20.0,
                )
        if kind == "import_cfg" and rel.endswith(".import"):
            seed_src = SEED_ROOT / rel.removesuffix(".import")
            if seed_src.is_file() and not seed_src.is_symlink():
                shutil.copyfile(seed_src, proj / "_cua_seed_source.png")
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
                    if kind == "project" and _PROJ_CFG_ERR_RE.search(r.stderr):
                        parsed["ok"] = False
                        parsed["config_valid"] = False
                        parsed["project_name"] = "INVALID_CONFIG"
                        parsed["main_scene"] = "INVALID_CONFIG"
                        parsed["main_scene_loadable"] = False
                    if kind == "bus" and _BUS_PARSE_ERR_RE.search(r.stderr):
                        parsed["ok"] = False
                        parsed["bus_layout"] = "INVALID_PARSE_ERROR"
                    return parsed
        return {"ok": False, "probe_error": f"no CUA_JSON (rc={r.returncode})"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "probe_error": str(exc)[:120]}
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

    tmp = grade._mk_stock_tmp("cua-gdchk-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False)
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


def _stock_check_signal_callable(root: Path, proj_name: str, script_res: str, method_name: str) -> bool:
    """Verify inside UID-10006 isolation that script_res defines a 0-arg-callable method_name."""
    if not GOLD_BIN.is_file() or not os.access(GOLD_BIN, os.X_OK):
        return True
    try:
        from verifier import grade
    except ImportError:
        return True
    src_proj = root / proj_name
    if not src_proj.is_dir() or src_proj.is_symlink():
        return False
    tmp = grade._mk_stock_tmp("cua-sigchk-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        _copy_project_for_stock(src_proj, proj, neutralize_gd=False)
        if not (proj / "project.godot").is_file():
            (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CuaSig"\n')
        _write_global_class_cache(proj)
        (proj / "_cua_sig.gd").write_text(_CUA_CHECK_SIGNAL_GD, encoding="utf-8")
        r = grade._run_stock_isolated(
            GOLD_BIN,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://_cua_sig.gd", "--", script_res, method_name],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=20.0,
        )
        return r.returncode == 0 and "SIG_CALLABLE:true" in r.stdout
    except Exception:  # noqa: BLE001
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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
    if "eff_alpha" in nd and isinstance(nd["eff_alpha"], (int, float)):
        details.append(f"alpha={_fmt_f32(nd['eff_alpha'])}")
    if "font_alpha" in nd and isinstance(nd["font_alpha"], (int, float)):
        details.append(f"falpha={_fmt_f32(nd['font_alpha'])}")
    if nd.get("clipped"):
        details.append("clipped=true")
    if "layers" in nd and isinstance(nd["layers"], int):
        details.append(f"layers={nd['layers']}")
    if "has_mesh" in nd:
        details.append(f"mesh={'true' if nd['has_mesh'] else 'false'}")
    if "psize" in nd and isinstance(nd["psize"], list):
        details.append(f"psize=({','.join(_fmt_f32(x) for x in nd['psize'])})")
    if "bsize" in nd and isinstance(nd["bsize"], list):
        details.append(f"bsize=({','.join(_fmt_f32(x) for x in nd['bsize'])})")
    if "shader" in nd and isinstance(nd["shader"], str):
        details.append(f"shader={nd['shader']}")
    if "color" in nd and isinstance(nd["color"], list):
        details.append(f"color=({','.join(_fmt_f32(x) for x in nd['color'])})")
    if "text" in nd and isinstance(nd["text"], str):
        txt = nd["text"]
        if len(txt) > 80:
            details.append(f"text={txt[:64]!r}...(len={len(txt)})")
        else:
            details.append(f"text={txt!r}")
        if "vchars" in nd or "vratio" in nd:
            vc = nd.get("vchars", -1)
            vr = nd.get("vratio", 1.0)
            vc_ok = (isinstance(vc, int) and (vc == -1 or vc >= len(txt))) and (
                isinstance(vr, (int, float)) and float(vr) >= 1.0
            )
            details.append("vchars=all" if vc_ok else f"vchars={vc}/{_fmt_f32(vr)}")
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


def _evaluate_bus_target(buses: list[dict[str, object]], bus_name: str | None) -> bool:
    if not bus_name:
        return False
    for b in buses:
        if b.get("idx") == 1 and b.get("name") == bus_name and b.get("bypass") is False:
            effs = b.get("effects", [])
            if isinstance(effs, list) and any(
                isinstance(ef, dict)
                and ef.get("idx") == 0
                and ef.get("class") == "AudioEffectReverb"
                and ef.get("enabled") is True
                for ef in effs
            ):
                return True
    return False


def _evaluate_signal_conn_ok(
    root: Path,
    rel: str,
    conn_objs: list[dict[str, object]],
    root_script_res: str | None,
) -> bool:
    """Verify Box.mouse_entered->.:_on_box_mouse_entered with 0 binds/unbinds and real 0-arg callable receiver."""
    proj_name = Path(rel).parts[0] if len(Path(rel).parts) >= 2 else ""
    for c in conn_objs:
        cflags = c.get("flags", 0)
        flags_int = int(cflags) if isinstance(cflags, int) else 0
        if (
            c.get("source") == "Box"
            and c.get("signal") == "mouse_entered"
            and c.get("target") == "."
            and c.get("method") == "_on_box_mouse_entered"
            and c.get("binds_count", 0) == 0
            and c.get("unbinds", 0) == 0
            and (flags_int & 0x1D) == 0  # Reject DEFERRED (1), ONE_SHOT (4), REFERENCE_COUNTED (8), APPEND_SOURCE (16)
        ):
            if not root_script_res or not proj_name:
                return False
            return _stock_check_signal_callable(root, proj_name, root_script_res, "_on_box_mouse_entered")
    return False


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
            times = tr.get("times", [])
            vals = tr.get("vals", [])
            vtypes = tr.get("vtypes")
            types_ok = vtypes is None or (isinstance(vtypes, list) and vtypes == ["Vector2", "Vector2", "Vector2"])
            if (
                tpath == "Mover:position"
                and ttype in (0, "value")
                and en is True
                and resolves_direct is True
                and types_ok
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
        p1 = sampled.get("p1")
        p15 = sampled.get("p15")
        if _format_anim_val(p1) != "(280,60)" or _format_anim_val(p15) != "(200,60)":
            playback_ok = False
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
                # 1. Isolated --main-pack launch checking BOTH rc==0 AND clean stderr (no ERROR:/SCRIPT ERROR:)
                r = grade._run_stock_isolated(
                    GOLD_BIN,
                    ["--headless", "--quit", "--main-pack", str(staged_pck)],
                    tmp_root=tmp,
                    cwd=work,
                    home=home,
                    timeout=25.0,
                )
                has_err = bool(_PCK_STDERR_ERR_RE.search(r.stderr))
                launch_ok = (r.returncode == 0) and (not has_err)
                info["pck_launch_ok"] = launch_ok
                if has_err:
                    err_lines = [ln.strip() for ln in r.stderr.splitlines() if "ERROR:" in ln]
                    info["pck_launch_err"] = err_lines[0][:160] if err_lines else "stderr error"
                # 2. Exact SCORE=<init_score> line check (detect candidates after lstrip, verify exact raw line)
                want_score = params.get("init_score")
                if want_score:
                    score_lines = [
                        ln.rstrip("\r\n")
                        for ln in r.stdout.splitlines()
                        if ln.lstrip().startswith("SCORE=")
                    ]
                    info["pck_score_exact"] = bool(score_lines) and all(
                        ln == f"SCORE={want_score}" for ln in score_lines
                    )
                # 3. Boot pack's ACTUAL startup scene via --main-pack and verify in-tree drawable Box & Title
                want_title = params.get("title_text", "")
                if want_title:
                    chk_script = tmp / "_chk_pck.gd"
                    chk_script.write_text(_CUA_CHECK_PCK_SCENE_GD, encoding="utf-8")
                    r2 = grade._run_stock_isolated(
                        GOLD_BIN,
                        [
                            "--headless",
                            "--main-pack",
                            str(staged_pck),
                            "--script",
                            str(chk_script),
                            "--",
                            want_title,
                        ],
                        tmp_root=tmp,
                        cwd=work,
                        home=home,
                        timeout=25.0,
                    )
                    info["pck_scene_ok"] = r2.returncode == 0 and "PCK_SCENE_OK:true" in r2.stdout
                info["pck_stdout"] = " ".join(r.stdout.splitlines())[:200]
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
        ov_hash = hashlib.sha256()
        has_ov_file = False
        for ov_name in ("override.cfg", "project.binary"):
            ov_raw, ov_err = _read_bytes_safe(root, str(proj_dir_rel / ov_name))
            if ov_err is None and ov_raw is not None:
                has_ov_file = True
                ov_hash.update(ov_name.encode() + b"\x00" + ov_raw + b"\x00")
        info["override_sha256"] = ov_hash.hexdigest()[:16] if has_ov_file else "NONE"
        if stock is not None:
            info["config_valid"] = bool(stock.get("config_valid", False)) and bool(stock.get("ok", False))
            info["override_cfg"] = bool(stock.get("override_cfg", False))
            info["project_name"] = stock.get("project_name", "INVALID_CONFIG")
            info["main_scene"] = stock.get("main_scene", "INVALID_CONFIG")
            info["main_scene_loadable"] = bool(stock.get("main_scene_loadable", False))
        else:
            app_name, ms, loadable, _, _, _ = _parse_project_application_fallback(root, rel, txt)
            info["config_valid"] = ver_fb
            info["override_cfg"] = ov_fb
            info["project_name"] = app_name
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
        if stock is not None:
            imp_ok = bool(stock.get("ok", False))
            info["import_valid"] = imp_ok
            if not imp_ok:
                info["import_mipmaps_param"] = "INVALID_CONFIG"
            elif not bool(stock.get("mipmaps_param_typed", False)):
                info["import_mipmaps_param"] = "MISSING_OR_UNTYPED"
            else:
                info["import_mipmaps_param"] = bool(stock.get("mipmaps_param", False))
            info["import_product_loadable"] = bool(stock.get("product_loadable", False))
            info["import_product_mipmaps"] = bool(stock.get("product_mipmaps", False))
            info["import_product_content_ok"] = bool(stock.get("product_content_ok", False))
        else:
            v, mip = _parse_import_fallback(txt)
            info["import_valid"] = v
            info["import_mipmaps_param"] = mip

    if is_tscn:
        stock = _stock_inspect_cua(root, rel, "tscn")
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
                for sres in attached_scripts:
                    srel = f"{proj_name}/{sres.removeprefix('res://')}"
                    schk = _stock_check_gdscript(root, srel)
                    if schk is False:
                        scripts_valid = False
                        break
                info["scene_scripts_valid"] = bool(stock.get("script_bind_ok", True)) and scripts_valid
                info["scene_loadable"] = True
                all_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw)
                key_s = "; ".join(_format_stock_node(nd) for nd in nodes_raw if _is_key_node_dict(nd))
                tgt_s = _select_target_nodes(rel, nodes_raw, params)
                info["nodes"] = all_s
                info["key_nodes"] = key_s
                if tgt_s:
                    info["target_nodes"] = tgt_s
                root_script = next((str(nd["script"]) for nd in nodes_raw if nd.get("path") == "." and "script" in nd), None)
                conns = stock.get("connections", [])
                conn_objs = [c for c in stock.get("conn_objs", []) if isinstance(c, dict)]
                if isinstance(conns, list) and conns:
                    info["connections"] = [str(c) for c in conns]
                if rel == "demo_2d/main.tscn":
                    info["signal_conn_ok"] = _evaluate_signal_conn_ok(root, rel, conn_objs, root_script)
                anims = stock.get("anims", {})
                if isinstance(anims, dict) and anims:
                    info["anim_players"] = anims
            else:
                info["scene_scripts_valid"] = False
                info["scene_loadable"] = False
                info["nodes"] = "SCENE_LOAD_FAILED"
                info["key_nodes"] = "SCENE_LOAD_FAILED"
                info["target_nodes"] = "SCENE_LOAD_FAILED"
                if rel == "demo_2d/main.tscn":
                    info["signal_conn_ok"] = False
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
            has_ap, aps = _extract_named_animations_fallback(txt)
            if has_ap:
                info["anim_players"] = aps

    if is_bus:
        stock = _stock_inspect_cua(root, rel, "bus")
        if stock is not None:
            valid = bool(stock.get("ok", False))
            active_ok = bool(stock.get("layout_is_active", True))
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
            info["has_box_handler"] = _stock_check_signal_callable(root, parts[0], sres, "_on_box_mouse_entered")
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
        if "config_valid" in ref_info:
            print(f"PROJECT_CONFIG_VALID_REF: {ref_info['config_valid']}")
            print(f"OVERRIDE_CFG_REF: {ref_info['override_cfg']}")
            print(f"OVERRIDE_SHA256_REF: {ref_info.get('override_sha256', 'NONE')}")
            print(f"PROJECT_NAME_REF: {ref_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_REF: {ref_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_REF: {ref_info['main_scene_loadable']}")
        if "config_valid" in sub_info:
            print(f"PROJECT_CONFIG_VALID_SUB: {sub_info['config_valid']}")
            print(f"OVERRIDE_CFG_SUB: {sub_info['override_cfg']}")
            print(f"OVERRIDE_SHA256_SUB: {sub_info.get('override_sha256', 'NONE')}")
            print(f"PROJECT_NAME_SUB: {sub_info['project_name']}")
            print(f"MAIN_SCENE_RESOLVED_SUB: {sub_info['main_scene']}")
            print(f"MAIN_SCENE_LOADABLE_SUB: {sub_info['main_scene_loadable']}")

    if "export_presets_valid" in ref_info:
        print(f"EXPORT_PRESETS_VALID_REF: {ref_info['export_presets_valid']}")
        print(f"EXPORT_LINUX_PRESET_REF: {ref_info['export_linux_preset']}")
    if "export_presets_valid" in sub_info:
        print(f"EXPORT_PRESETS_VALID_SUB: {sub_info['export_presets_valid']}")
        print(f"EXPORT_LINUX_PRESET_SUB: {sub_info['export_linux_preset']}")

    if "import_valid" in ref_info:
        print(f"IMPORT_VALID_REF: {ref_info['import_valid']}")
        print(f"IMPORT_MIPMAPS_PARAM_REF: {ref_info['import_mipmaps_param']}")
        if "import_product_loadable" in ref_info:
            print(f"IMPORT_PRODUCT_LOADABLE_REF: {ref_info['import_product_loadable']}")
            print(f"IMPORT_PRODUCT_MIPMAPS_REF: {ref_info['import_product_mipmaps']}")
            print(f"IMPORT_PRODUCT_CONTENT_OK_REF: {ref_info.get('import_product_content_ok', False)}")
    if "import_valid" in sub_info:
        print(f"IMPORT_VALID_SUB: {sub_info['import_valid']}")
        print(f"IMPORT_MIPMAPS_PARAM_SUB: {sub_info['import_mipmaps_param']}")
        if "import_product_loadable" in sub_info:
            print(f"IMPORT_PRODUCT_LOADABLE_SUB: {sub_info['import_product_loadable']}")
            print(f"IMPORT_PRODUCT_MIPMAPS_SUB: {sub_info['import_product_mipmaps']}")
            print(f"IMPORT_PRODUCT_CONTENT_OK_SUB: {sub_info.get('import_product_content_ok', False)}")

    if "scene_loadable" in ref_info:
        print(f"SCENE_LOADABLE_REF: {ref_info['scene_loadable']}")
        if "scene_scripts_valid" in ref_info:
            print(f"SCENE_SCRIPTS_VALID_REF: {ref_info['scene_scripts_valid']}")
    if "scene_loadable" in sub_info:
        print(f"SCENE_LOADABLE_SUB: {sub_info['scene_loadable']}")
        if "scene_scripts_valid" in sub_info:
            print(f"SCENE_SCRIPTS_VALID_SUB: {sub_info['scene_scripts_valid']}")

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
            print(f"BUS_LAYOUT_ACTIVE_REF: {ref_info.get('bus_layout_active', True)}")
            print(f"BUS_TARGET_OK_REF: {ref_info.get('bus_target_ok', False)}")
        if "bus_layout" in sub_info:
            print(f"BUS_LAYOUT_VALID_SUB: {sub_info.get('bus_layout_valid', False)}")
            print(f"BUS_LAYOUT_ACTIVE_SUB: {sub_info.get('bus_layout_active', True)}")
            print(f"BUS_TARGET_OK_SUB: {sub_info.get('bus_target_ok', False)}")
        if "bus_layout" in ref_info and "bus_layout" in sub_info:
            rbl = str(ref_info["bus_layout"])
            sbl = str(sub_info["bus_layout"])
            bl_ok = (
                bool(ref_info.get("bus_layout_valid"))
                and bool(sub_info.get("bus_layout_valid"))
                and bool(ref_info.get("bus_layout_active", True))
                and bool(sub_info.get("bus_layout_active", True))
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
