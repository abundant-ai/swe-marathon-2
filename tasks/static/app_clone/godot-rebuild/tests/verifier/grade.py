"""Live A/B gold vs submission case grader for Godot 4.8-stable."""
from __future__ import annotations

import concurrent.futures
import errno
import hashlib
import json
import os
import pwd
import queue
import re
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .compare import (
    compare_file,
    compare_png,
    compare_text,
    compare_xml,
    extract_import_dests,
    mask_import_terminal,
    mask_terminal,
    mask_visual_terminal,
    validate_wav,
)
from .contracts import EvaluationError
from .harness import NETNS, kill_user, netns_works, reset_shared_paths, setarch_prefix

MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_BYTES = 4 * 1024 * 1024
UNSTABLE_LIMIT = 0.05
SUB_WORKER_UIDS = (10001, 10003, 10004, 10005)
STOCK_PROBE_UID = 10006
SUB_WORK_ROOT = Path("/work")
SUB_HOME_ROOT = Path("/tmp/case-homes")
_USER_ARTIFACT_EXTS = {".scn", ".res", ".glb", ".gltf", ".pck", ".tscn", ".tres", ".zip", ".png", ".wav"}
_USER_SKIP_DIRS = {".godot", "logs", "shader_cache", "vulkan"}
_CROSS_BINARY_EXTS = {".scn", ".res", ".glb", ".gltf", ".translation"}
_IMPORT_PRODUCT_EXTS = {".scn", ".res", ".mesh", ".ctex", ".sample", ".translation"}
_COMP_BIN_RE = re.compile(r"^user://(?:.*/)?c_(\d+)\.bin$")
_X11_TOKEN_ALPHABET = "abcdeghjkmnpqrstuvwxyz"
_STOCK_PROBE_LOCK = threading.Lock()
_STOCK_PROBE_BASE = Path("/run/verifier-stockprobe")
_STOCK_ISO_VERIFIED = False

_STOCK_INSPECT_GD = '''extends SceneTree
func _dump_mesh(m: Mesh) -> String:
	var aabb = m.get_aabb()
	var sc = m.get_surface_count()
	var sinfo: Array[String] = []
	for i in range(sc):
		var pt: int = int(m.surface_get_primitive_type(i))
		var arrs = m.surface_get_arrays(i)
		var verts = arrs[Mesh.ARRAY_VERTEX] if arrs.size() > Mesh.ARRAY_VERTEX and arrs[Mesh.ARRAY_VERTEX] != null else PackedVector3Array()
		var idxs = arrs[Mesh.ARRAY_INDEX] if arrs.size() > Mesh.ARRAY_INDEX and arrs[Mesh.ARRAY_INDEX] != null else PackedInt32Array()
		var vcnt = verts.size()
		var icnt = idxs.size()
		var is_tri = (pt == Mesh.PRIMITIVE_TRIANGLES or pt == Mesh.PRIMITIVE_TRIANGLE_STRIP)
		var tri_idxs := PackedInt32Array()
		if pt == Mesh.PRIMITIVE_TRIANGLES:
			if icnt >= 3:
				for t in range(0, icnt - 2, 3):
					tri_idxs.append(idxs[t])
					tri_idxs.append(idxs[t + 1])
					tri_idxs.append(idxs[t + 2])
			elif vcnt >= 3:
				for t in range(0, vcnt - 2, 3):
					tri_idxs.append(t)
					tri_idxs.append(t + 1)
					tri_idxs.append(t + 2)
		elif pt == Mesh.PRIMITIVE_TRIANGLE_STRIP:
			var scnt = icnt if icnt >= 3 else vcnt
			for t in range(0, scnt - 2):
				var a = idxs[t] if icnt >= 3 else t
				var b = idxs[t + 1] if icnt >= 3 else (t + 1)
				var c = idxs[t + 2] if icnt >= 3 else (t + 2)
				if (t % 2) == 0:
					tri_idxs.append(a); tri_idxs.append(b); tri_idxs.append(c)
				else:
					tri_idxs.append(b); tri_idxs.append(a); tri_idxs.append(c)
		var svol := 0.0
		var nsum := Vector3.ZERO
		if is_tri and tri_idxs.size() >= 3:
			for t in range(0, tri_idxs.size() - 2, 3):
				var v0: Vector3 = verts[tri_idxs[t]]
				var v1: Vector3 = verts[tri_idxs[t + 1]]
				var v2: Vector3 = verts[tri_idxs[t + 2]]
				var cr = (v1 - v0).cross(v2 - v0)
				nsum += cr
				svol += v0.dot(v1.cross(v2)) / 6.0
		var norms = arrs[Mesh.ARRAY_NORMAL] if arrs.size() > Mesh.ARRAY_NORMAL and arrs[Mesh.ARRAY_NORMAL] != null else PackedVector3Array()
		var tangs = arrs[Mesh.ARRAY_TANGENT] if arrs.size() > Mesh.ARRAY_TANGENT and arrs[Mesh.ARRAY_TANGENT] != null else PackedFloat32Array()
		var uvs = arrs[Mesh.ARRAY_TEX_UV] if arrs.size() > Mesh.ARRAY_TEX_UV and arrs[Mesh.ARRAY_TEX_UV] != null else PackedVector2Array()
		var has_n = norms.size() > 0
		var has_t = tangs.size() >= 4
		var has_uv = uvs.size() > 0
		var use_idx = icnt >= 3
		var tri_cnt = (tri_idxs.size() / 3) if is_tri else 0
		var corner_cnt = tri_idxs.size() if is_tri else 0
		var vn_s = "vn=none"
		if has_n and corner_cnt > 0:
			var nabs := Vector3.ZERO
			var nvec := Vector3.ZERO
			var nc := 0
			for ci in range(corner_cnt):
				var vi = tri_idxs[ci]
				if vi >= 0 and vi < norms.size():
					var nv: Vector3 = norms[vi]
					nabs += Vector3(absf(nv.x), absf(nv.y), absf(nv.z))
					nvec += nv
					nc += 1
			var ndot_sum := 0.0
			for t in range(0, corner_cnt - 2, 3):
				var i0 = tri_idxs[t]
				var i1 = tri_idxs[t + 1]
				var i2 = tri_idxs[t + 2]
				if i0 < vcnt and i1 < vcnt and i2 < vcnt and i0 < norms.size() and i1 < norms.size() and i2 < norms.size():
					var fcr = (verts[i1] - verts[i0]).cross(verts[i2] - verts[i0])
					ndot_sum += fcr.dot(norms[i0] + norms[i1] + norms[i2]) / 3.0
			if nc > 0:
				vn_s = "vn=%s:%s:nd=%.2f" % [
					str((nabs / float(nc)).snapped(Vector3(0.02, 0.02, 0.02))),
					str((nvec / float(nc)).snapped(Vector3(0.02, 0.02, 0.02))),
					snappedf(ndot_sum, 0.02),
				]
		var tan_s = "tan=none"
		if has_t and corner_cnt > 0:
			var tw_sum := 0.0
			var tw_cnt := 0
			var ta_sum := 0.0
			var ba_sum := 0.0
			var tb_cnt := 0
			for t in range(0, corner_cnt - 2, 3):
				var i0 = tri_idxs[t]
				var i1 = tri_idxs[t + 1]
				var i2 = tri_idxs[t + 2]
				if i0 < vcnt and i1 < vcnt and i2 < vcnt:
					var e1: Vector3 = verts[i1] - verts[i0]
					var e2: Vector3 = verts[i2] - verts[i0]
					var fcr: Vector3 = e1.cross(e2)
					var fn_u: Vector3 = fcr.normalized() if fcr.length() > 1e-8 else Vector3.UP
					var has_gframe := false
					var geo_t := Vector3.ZERO
					var geo_b := Vector3.ZERO
					if has_uv and i0 < uvs.size() and i1 < uvs.size() and i2 < uvs.size():
						var duv1: Vector2 = uvs[i1] - uvs[i0]
						var duv2: Vector2 = uvs[i2] - uvs[i0]
						var det: float = duv1.x * duv2.y - duv2.x * duv1.y
						if absf(det) > 1e-8:
							var gt: Vector3 = (e1 * duv2.y - e2 * duv1.y) / det
							var gb: Vector3 = (e2 * duv1.x - e1 * duv2.x) / det
							if gt.length() > 1e-8 and gb.length() > 1e-8:
								geo_t = gt.normalized()
								geo_b = gb.normalized()
								has_gframe = true
					for vi in [i0, i1, i2]:
						if vi >= 0 and (vi * 4 + 3) < tangs.size():
							var tv := Vector3(tangs[vi * 4], tangs[vi * 4 + 1], tangs[vi * 4 + 2])
							var tw: float = tangs[vi * 4 + 3]
							tw_sum += tw
							tw_cnt += 1
							if has_gframe:
								var nv_u: Vector3 = norms[vi] if (has_n and vi < norms.size()) else fn_u
								var bv: Vector3 = nv_u.cross(tv) * tw
								ta_sum += tv.dot(geo_t)
								ba_sum += bv.dot(geo_b)
								tb_cnt += 1
			if tw_cnt > 0:
				var tw_m = snappedf(tw_sum / float(tw_cnt), 0.02)
				var ta_m = snappedf(ta_sum / float(tb_cnt), 0.02) if tb_cnt > 0 else 0.0
				var ba_m = snappedf(ba_sum / float(tb_cnt), 0.02) if tb_cnt > 0 else 0.0
				tan_s = "tan=%.2f:%.2f:%.2f" % [tw_m, ta_m, ba_m]
		var uv_s = "uv=none"
		if has_uv and corner_cnt > 0:
			var umin := Vector2(1e9, 1e9)
			var umax := Vector2(-1e9, -1e9)
			var usum := Vector2.ZERO
			var vcent := Vector3.ZERO
			var valid_c := 0
			for ci in range(corner_cnt):
				var vi = tri_idxs[ci]
				if vi >= 0 and vi < vcnt and vi < uvs.size():
					var u: Vector2 = uvs[vi]
					umin.x = minf(umin.x, u.x); umin.y = minf(umin.y, u.y)
					umax.x = maxf(umax.x, u.x); umax.y = maxf(umax.y, u.y)
					usum += u
					vcent += verts[vi]
					valid_c += 1
			if valid_c > 0:
				vcent /= float(valid_c)
				var ux_mom := Vector3.ZERO
				var uy_mom := Vector3.ZERO
				var un_mom := Vector3.ZERO
				for ci in range(corner_cnt):
					var vi = tri_idxs[ci]
					if vi >= 0 and vi < vcnt and vi < uvs.size():
						var dv: Vector3 = verts[vi] - vcent
						var uk: Vector2 = uvs[vi]
						ux_mom += dv * uk.x
						uy_mom += dv * uk.y
						if vi < norms.size():
							un_mom += dv.cross(norms[vi]) * uk.x
				ux_mom /= float(valid_c)
				uy_mom /= float(valid_c)
				un_mom /= float(valid_c)
				var uv_area := 0.0
				for t in range(0, corner_cnt - 2, 3):
					var i0 = idxs[t] if use_idx else t
					var i1 = idxs[t + 1] if use_idx else (t + 1)
					var i2 = idxs[t + 2] if use_idx else (t + 2)
					if i0 < uvs.size() and i1 < uvs.size() and i2 < uvs.size():
						var d1: Vector2 = uvs[i1] - uvs[i0]
						var d2: Vector2 = uvs[i2] - uvs[i0]
						uv_area += 0.5 * (d1.x * d2.y - d1.y * d2.x)
				uv_s = "uv=%s..%s:%s:a=%.3f:ux=%s:uy=%s:un=%s" % [
					str(umin.snapped(Vector2(0.02, 0.02))),
					str(umax.snapped(Vector2(0.02, 0.02))),
					str((usum / float(valid_c)).snapped(Vector2(0.02, 0.02))),
					uv_area,
					str(ux_mom.snapped(Vector3(0.02, 0.02, 0.02))),
					str(uy_mom.snapped(Vector3(0.02, 0.02, 0.02))),
					str(un_mom.snapped(Vector3(0.02, 0.02, 0.02))),
				]
		var smat = m.surface_get_material(i)
		var mat_s = "mat=(1.00,1.00,1.00,1.00,r=1.00,m=0.00,em=(0.00,0.00,0.00,0),atex=null)"
		if smat is BaseMaterial3D:
			var ac: Color = smat.albedo_color
			var atex_s = _dump_tex(smat.albedo_texture) if smat.albedo_texture != null else "null"
			var em_c: Color = smat.emission * smat.emission_energy_multiplier if smat.emission_enabled else Color(0, 0, 0)
			mat_s = "mat=(%.2f,%.2f,%.2f,%.2f,r=%.2f,m=%.2f,em=(%.2f,%.2f,%.2f,%d),atex=%s)" % [
				ac.r, ac.g, ac.b, ac.a, smat.roughness, smat.metallic,
				em_c.r, em_c.g, em_c.b, 1 if smat.emission_enabled else 0, atex_s,
			]
		elif smat != null:
			mat_s = "mat=%s" % smat.get_class()
		var pt_norm = Mesh.PRIMITIVE_TRIANGLES if is_tri else pt
		sinfo.append("pt=%d:tris=%d:vol=%.3f:n=%s:%s:%s:%s:%s" % [pt_norm, tri_cnt, svol, str(nsum.snapped(Vector3(0.01, 0.01, 0.01))), vn_s, tan_s, uv_s, mat_s])
	return "%s aabb=%s|%s surfs=%d(%s)" % [
		m.get_class(),
		str(aabb.position.snapped(Vector3(0.01, 0.01, 0.01))),
		str(aabb.size.snapped(Vector3(0.01, 0.01, 0.01))),
		sc,
		",".join(sinfo),
	]

func _dump_tex(t: Texture2D) -> String:
	if t == null:
		return "null"
	var extra := ""
	if (t is GradientTexture1D or t is GradientTexture2D) and t.gradient != null:
		var g: Gradient = t.gradient
		var gpts: Array[String] = []
		for i in range(g.get_point_count()):
			var gc = g.get_color(i)
			gpts.append("%.3f:(%.2f,%.2f,%.2f,%.2f)" % [g.get_offset(i), gc.r, gc.g, gc.b, gc.a])
		var gmeta := "im=%d,ics=%d" % [g.interpolation_mode, g.interpolation_color_space]
		if t is GradientTexture2D:
			gmeta += ",fill=%d,ff=%s,ft=%s,rep=%d,hdr=%d" % [
				t.fill,
				str(t.fill_from.snapped(Vector2(0.001, 0.001))),
				str(t.fill_to.snapped(Vector2(0.001, 0.001))),
				t.repeat,
				1 if t.use_hdr else 0,
			]
		elif t is GradientTexture1D:
			gmeta += ",hdr=%d" % [1 if t.use_hdr else 0]
		extra = ",%s,grad=[%s]" % [gmeta, ";".join(gpts)]
	var w = t.get_width()
	var h = t.get_height()
	var img = t.get_image()
	if img == null or w <= 0 or h <= 0:
		return "%s(%dx%d,no_img%s)" % [t.get_class(), w, h, extra]
	if img.is_compressed():
		img.decompress()
	var pts = [Vector2i(0, 0), Vector2i(w / 2, h / 2), Vector2i(w - 1, 0), Vector2i(0, h - 1), Vector2i(w - 1, h - 1)]
	var pvals: Array[String] = []
	for pt in pts:
		var c = img.get_pixelv(pt)
		pvals.append("(%.2f,%.2f,%.2f,%.2f)" % [c.r, c.g, c.b, c.a])
	# Full-image spatial 4x4 grid averages (detects interior pixel mutations while tolerating minor codec rounding)
	var gx = mini(4, w)
	var gy = mini(4, h)
	var gvals: Array[String] = []
	var step_x = maxi(1, w / 64)
	var step_y = maxi(1, h / 64)
	for cy in range(gy):
		var y0 = int(cy * h / gy)
		var y1 = int((cy + 1) * h / gy)
		for cx in range(gx):
			var x0 = int(cx * w / gx)
			var x1 = int((cx + 1) * w / gx)
			var sr := 0.0
			var sg := 0.0
			var sb := 0.0
			var sa := 0.0
			var cnt := 0
			var yy = y0
			while yy < y1:
				var xx = x0
				while xx < x1:
					var px = img.get_pixel(xx, yy)
					sr += px.r
					sg += px.g
					sb += px.b
					sa += px.a
					cnt += 1
					xx += step_x
				yy += step_y
			if cnt > 0:
				gvals.append("(%.2f,%.2f,%.2f,%.2f)" % [sr / cnt, sg / cnt, sb / cnt, sa / cnt])
	return "%s(%dx%d,px=[%s],grid=[%s]%s)" % [t.get_class(), w, h, ",".join(pvals), ",".join(gvals), extra]

func _fmt_anim_val(v: Variant) -> String:
	if v is Vector3:
		return str(v.snapped(Vector3(0.05, 0.05, 0.05)))
	if v is Vector2:
		return str(v.snapped(Vector2(0.05, 0.05)))
	if v is Quaternion:
		var q: Quaternion = v.normalized()
		if q.w < 0.0:
			q = -q
		return "(%.2f,%.2f,%.2f,%.2f)" % [q.x, q.y, q.z, q.w]
	if v is float:
		return "%.2f" % v
	if v is Color:
		return "(%.2f,%.2f,%.2f,%.2f)" % [v.r, v.g, v.b, v.a]
	return str(v)

func _dump_anim(a: Animation) -> String:
	var tc = a.get_track_count()
	var tinfo: Array[String] = []
	var times: Array[float] = []
	if a.length <= 0.0:
		times.append(0.0)
	else:
		var n_steps: int = clampi(int(round(a.length * 60.0)), 30, 120)
		for ti in range(n_steps + 1):
			times.append(a.length * (float(ti) / float(n_steps)))
	for t in range(tc):
		var tt = a.track_get_type(t)
		var tp = str(a.track_get_path(t))
		var kc = a.track_get_key_count(t)
		var samples: Array[String] = []
		if kc > 0:
			for ts in times:
				if tt == Animation.TYPE_POSITION_3D:
					samples.append(_fmt_anim_val(a.position_track_interpolate(t, ts)))
				elif tt == Animation.TYPE_ROTATION_3D:
					samples.append(_fmt_anim_val(a.rotation_track_interpolate(t, ts)))
				elif tt == Animation.TYPE_SCALE_3D:
					samples.append(_fmt_anim_val(a.scale_track_interpolate(t, ts)))
				elif tt == Animation.TYPE_BLEND_SHAPE:
					samples.append(_fmt_anim_val(a.blend_shape_track_interpolate(t, ts)))
				elif tt == Animation.TYPE_VALUE:
					samples.append(_fmt_anim_val(a.value_track_interpolate(t, ts)))
				elif tt == Animation.TYPE_BEZIER:
					samples.append(_fmt_anim_val(a.bezier_track_interpolate(t, ts)))
			if samples.is_empty():
				for ki in range(min(kc, 6)):
					samples.append("%.2f" % a.track_get_key_time(t, ki))
		var en = 1 if a.track_is_enabled(t) else 0
		var interp = a.track_get_interpolation_type(t)
		var upd = a.value_track_get_update_mode(t) if tt == Animation.TYPE_VALUE else -1
		tinfo.append("t%d:%d:e%d:i%d:u%d:c%d:%s:%d[%s]" % [t, tt, en, interp, upd, 1 if a.track_is_compressed(t) else 0, tp, kc, ";".join(samples)])
	return "Animation(len=%.3f,loop=%d,tracks=%d,%s)" % [a.length, a.loop_mode, tc, "|".join(tinfo)]

func _dump_res_brief(r: Resource) -> String:
	if r is Mesh:
		return _dump_mesh(r)
	if r is BaseMaterial3D:
		return _dump_generic_res(r, 0)
	if r is Translation:
		var keys: Array[String] = []
		for mk in r.get_message_list():
			var ks = str(mk)
			if not keys.has(ks):
				keys.append(ks)
		var da = DirAccess.open("res://")
		if da != null:
			da.list_dir_begin()
			var fn = da.get_next()
			while fn != "":
				if not da.current_is_dir() and fn.to_lower().ends_with(".csv"):
					var f = FileAccess.open("res://" + fn, FileAccess.READ)
					if f != null:
						var first = true
						while not f.eof_reached():
							var row = f.get_csv_line()
							if first:
								first = false
								continue
							if row.size() >= 1 and row[0] != "" and not keys.has(row[0]):
								keys.append(row[0])
				fn = da.get_next()
			da.list_dir_end()
		keys.sort()
		var pairs: Array[String] = []
		for k in keys:
			pairs.append("%s=%s" % [k, str(r.get_message(k))])
		return "Translation(locale=%s,msgs=[%s])" % [r.locale, ";".join(pairs)]
	if r is Animation:
		return _dump_anim(r)
	if r is Texture2D:
		return _dump_tex(r)
	if r is AudioStreamWAV:
		var wd: PackedByteArray = r.data
		var whc = HashingContext.new()
		whc.start(HashingContext.HASH_SHA256)
		whc.update(wd)
		return "AudioStreamWAV(fmt=%d,rate=%d,stereo=%d,loop=%d:%d..%d,bytes=%d,sha=%s)" % [
			r.format, r.mix_rate, 1 if r.stereo else 0, r.loop_mode, r.loop_begin, r.loop_end,
			wd.size(), whc.finish().hex_encode().substr(0, 16)
		]
	return _dump_generic_res(r, 0)

func _fmt_prop_val(v: Variant, depth: int) -> String:
	if v == null:
		return "null"
	if v is float:
		return "%.3f" % v
	if v is Vector2:
		return str(v.snapped(Vector2(0.001, 0.001)))
	if v is Vector3:
		return str(v.snapped(Vector3(0.001, 0.001, 0.001)))
	if v is Color:
		return "(%.3f,%.3f,%.3f,%.3f)" % [v.r, v.g, v.b, v.a]
	if v is Resource:
		if depth >= 2:
			return v.get_class()
		return _dump_res_brief(v)
	if v is Array:
		var out: Array[String] = []
		for i in range(mini(v.size(), 16)):
			out.append(_fmt_prop_val(v[i], depth + 1))
		return "[%s](n=%d)" % [",".join(out), v.size()]
	if v is PackedFloat32Array or v is PackedInt32Array or v is PackedVector2Array or v is PackedVector3Array or v is PackedColorArray:
		var out: Array[String] = []
		for i in range(mini(v.size(), 16)):
			out.append(_fmt_prop_val(v[i], depth + 1))
		return "P[%s](n=%d)" % [",".join(out), v.size()]
	if v is PackedByteArray:
		var hc = HashingContext.new()
		hc.start(HashingContext.HASH_SHA256)
		hc.update(v)
		return "Bytes(%d:%s)" % [v.size(), hc.finish().hex_encode().substr(0, 12)]
	return str(v).substr(0, 64)

func _dump_generic_res(r: Resource, depth: int) -> String:
	var pnames: Array[String] = []
	for prop in r.get_property_list():
		var usage = int(prop.get("usage", 0))
		if (usage & PROPERTY_USAGE_STORAGE) == 0:
			continue
		var pn = str(prop.get("name", ""))
		if pn == "" or pn == "script" or pn == "resource_path" or pn == "resource_scene_unique_id" or pn.begins_with("metadata/"):
			continue
		pnames.append(pn)
	pnames.sort()
	var kv: Array[String] = []
	for pn in pnames:
		kv.append("%s=%s" % [pn, _fmt_prop_val(r.get(pn), depth + 1)])
	if kv.is_empty():
		return r.get_class()
	return "%s(%s)" % [r.get_class(), ",".join(kv)]

func _dump_node(n: Node, depth: int) -> void:
	var pad = "  ".repeat(depth)
	var parts: Array[String] = []
	if n is CanvasItem:
		parts.append("vis=%d" % (1 if n.visible else 0))
	elif n is Node3D:
		parts.append("vis=%d" % (1 if n.visible else 0))
	if n is Node2D:
		var t2: Transform2D = n.transform
		parts.append("pos=%s x=%s y=%s" % [
			t2.origin.snapped(Vector2(0.01, 0.01)),
			t2.x.snapped(Vector2(0.01, 0.01)),
			t2.y.snapped(Vector2(0.01, 0.01)),
		])
	elif n is Node3D:
		var b: Basis = n.transform.basis
		parts.append("pos=%s bx=%s by=%s bz=%s" % [
			n.position.snapped(Vector3(0.01, 0.01, 0.01)),
			b.x.snapped(Vector3(0.01, 0.01, 0.01)),
			b.y.snapped(Vector3(0.01, 0.01, 0.01)),
			b.z.snapped(Vector3(0.01, 0.01, 0.01)),
		])
	if n is MeshInstance3D and n.mesh != null:
		parts.append("mesh=[%s]" % _dump_mesh(n.mesh))
		if n.material_override is Resource:
			parts.append("mat=[%s]" % _dump_res_brief(n.material_override))
	if n is Camera3D:
		parts.append("cam=(proj=%d,fov=%.1f,near=%.3f,far=%.1f)" % [n.projection, n.fov, n.near, n.far])
	if n is Light3D:
		var lc: Color = n.light_color
		var lx := ""
		if n is OmniLight3D:
			lx = ",range=%.1f,atten=%.3f" % [n.omni_range, n.omni_attenuation]
		elif n is SpotLight3D:
			lx = ",range=%.1f,atten=%.3f,angle=%.1f,aatten=%.3f" % [n.spot_range, n.spot_attenuation, n.spot_angle, n.spot_angle_attenuation]
		parts.append("light=(e=%.2f,c=(%.2f,%.2f,%.2f)%s)" % [n.light_energy, lc.r, lc.g, lc.b, lx])
	if n is AnimationPlayer:
		var names = Array(n.get_animation_list())
		names.sort()
		var ainfo: Array[String] = []
		for an in names:
			var anim = n.get_animation(an)
			ainfo.append("%s=[%s]" % [str(an), _dump_anim(anim)])
		parts.append("anims=[%s]" % ",".join(ainfo))
	var mkeys = Array(n.get_meta_list())
	mkeys.sort()
	for mk in mkeys:
		var mv = n.get_meta(mk)
		if mv is Resource:
			parts.append("meta:%s=[%s]" % [str(mk), _dump_res_brief(mv)])
		else:
			parts.append("meta:%s=%s" % [str(mk), str(mv)])
	var extra = (" " + " ".join(parts)) if not parts.is_empty() else ""
	print("%sNODE %s:%s%s" % [pad, n.name, n.get_class(), extra])
	for c in n.get_children():
		_dump_node(c, depth + 1)

func _init():
	var args = OS.get_cmdline_user_args()
	if args.is_empty():
		print("NO_ARG")
		quit(2)
		return
	var target = args[0]
	var low = target.to_lower()
	if low.ends_with(".glb") or low.ends_with(".gltf"):
		var doc = GLTFDocument.new()
		var st = GLTFState.new()
		var err = doc.append_from_file(target, st)
		if err != OK:
			print("GLTF_ERR=%d" % err)
			quit(1)
			return
		var scene = doc.generate_scene(st)
		if scene == null:
			print("GLTF_NULL")
			quit(1)
			return
		print("GLTF_OK nodes=%d meshes=%d anims=%d" % [st.get_nodes().size(), st.get_meshes().size(), st.get_animations().size()])
		_dump_node(scene, 0)
		scene.free()
		quit(0)
		return
	var res = ResourceLoader.load(target, "", ResourceLoader.CACHE_MODE_IGNORE)
	if res == null:
		print("LOAD_NULL")
		quit(1)
		return
	print("RES_CLASS=%s" % res.get_class())
	if res is PackedScene:
		var inst = res.instantiate()
		if inst == null:
			print("INST_NULL")
			quit(1)
			return
		_dump_node(inst, 0)
		inst.free()
	else:
		print("RES_DETAIL=%s" % _dump_res_brief(res))
	quit(0)
'''


def _ensure_stockprobe_user_and_gold(gold_bin: Path) -> None:
    """Ensure dedicated STOCK_PROBE_UID (10006) exists and has execute-only (0710) access to gold_bin."""
    if os.geteuid() != 0:
        return
    try:
        pwd.getpwuid(STOCK_PROBE_UID)
    except KeyError:
        subprocess.run(
            ["useradd", "-M", "-u", str(STOCK_PROBE_UID), "-s", "/bin/bash", "stockprobe"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    for p in (gold_bin.parent.parent, gold_bin.parent, gold_bin):
        st = p.stat()
        if st.st_gid != STOCK_PROBE_UID or (st.st_mode & 0o777) != 0o710:
            os.chown(p, 0, STOCK_PROBE_UID)
            os.chmod(p, 0o710)


def _mk_stock_tmp(prefix: str) -> Path:
    """Create a stock-probe scratch directory outside /tmp when running as root so bind-mounting /tmp stays safe."""
    if os.geteuid() == 0:
        _STOCK_PROBE_BASE.mkdir(parents=True, exist_ok=True, mode=0o711)
        os.chmod(_STOCK_PROBE_BASE, 0o711)
        return Path(tempfile.mkdtemp(prefix=prefix, dir=_STOCK_PROBE_BASE))
    return Path(tempfile.mkdtemp(prefix=prefix))


def _run_stock_isolated(
    gold_bin: Path,
    args: list[str],
    *,
    tmp_root: Path,
    cwd: Path,
    home: Path,
    timeout: float = 30.0,
    raw_newlines: bool = False,
    use_display: bool = False,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Fail-closed execution of stock Godot on untrusted artifacts as UID 10006 inside private net+mount namespaces."""
    global _STOCK_ISO_VERIFIED
    as_root = os.geteuid() == 0
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": "/tmp",
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "GODOT_SILENCE_ROOT_WARNING": "1",
    }
    if use_display:
        env["DISPLAY"] = ":99"
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["GALLIUM_DRIVER"] = "llvmpipe"
    if extra_env:
        env.update(extra_env)
    with _STOCK_PROBE_LOCK:
        if as_root:
            try:
                _ensure_stockprobe_user_and_gold(gold_bin)
                priv_tmp = tmp_root / "priv_tmp"
                priv_vartmp = tmp_root / "priv_vartmp"
                priv_shm = tmp_root / "priv_shm"
                for d in (priv_tmp, priv_vartmp, priv_shm):
                    d.mkdir(parents=True, exist_ok=True)
                subprocess.run(["chown", "-R", f"{STOCK_PROBE_UID}:{STOCK_PROBE_UID}", str(tmp_root)], check=True)
                os.chmod(tmp_root, 0o700)
                for d in (priv_tmp, priv_vartmp, priv_shm):
                    os.chmod(d, 0o700)
                if not _STOCK_ISO_VERIFIED:
                    probe_iso = subprocess.run(
                        [
                            "unshare", "--user", "--map-root-user", "--net", "--mount", "--",
                            "/bin/sh", "-c",
                            'mount --bind "$1" /tmp && mount --bind "$2" /var/tmp && mount --bind "$3" /dev/shm',
                            "_", str(priv_tmp), str(priv_vartmp), str(priv_shm),
                        ],
                        user=STOCK_PROBE_UID,
                        group=STOCK_PROBE_UID,
                        extra_groups=[],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                    if probe_iso.returncode != 0:
                        raise EvaluationError(
                            f"stock artifact probe requires private user+net+mount isolation for UID {STOCK_PROBE_UID}: "
                            f"{probe_iso.stderr.strip()}"
                        )
                    _STOCK_ISO_VERIFIED = True
            except EvaluationError:
                raise
            except (OSError, subprocess.SubprocessError) as exc:
                raise EvaluationError(f"failed to isolate stock artifact probe under UID {STOCK_PROBE_UID}: {exc}") from exc
            who: dict[str, object] = {"user": STOCK_PROBE_UID, "group": STOCK_PROBE_UID, "extra_groups": []}
            if use_display:
                sh_body = (
                    'mount --bind "$1" /tmp && mount --bind "$2" /var/tmp && mount --bind "$3" /dev/shm && '
                    "mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix && "
                    "Xvfb :99 -screen 0 1280x800x24 -nolisten tcp -noreset >/dev/null 2>&1 & "
                    'XPID=$!; trap "kill $XPID 2>/dev/null || true" EXIT; '
                    "for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do "
                    "[ -S /tmp/.X11-unix/X99 ] && break; sleep 0.05; done; "
                    'shift 3; "$@"; RC=$?; kill $XPID 2>/dev/null || true; exit $RC'
                )
            else:
                sh_body = (
                    'mount --bind "$1" /tmp && mount --bind "$2" /var/tmp && mount --bind "$3" /dev/shm && '
                    'shift 3 && exec "$@"'
                )
            cmd = [
                "unshare", "--user", "--map-root-user", "--net", "--mount", "--",
                "/bin/sh", "-c",
                sh_body,
                "_", str(priv_tmp), str(priv_vartmp), str(priv_shm),
                str(gold_bin), *args,
            ]
        else:
            who = {}
            cmd = [str(gold_bin), *args]
        try:
            if raw_newlines:
                raw_p = subprocess.run(
                    cmd,
                    cwd=cwd,
                    env=env,
                    capture_output=True,
                    text=False,
                    timeout=timeout,
                    check=False,
                    **who,
                )
                return subprocess.CompletedProcess(
                    args=raw_p.args,
                    returncode=raw_p.returncode,
                    stdout=(raw_p.stdout or b"").decode("utf-8", errors="replace"),
                    stderr=(raw_p.stderr or b"").decode("utf-8", errors="replace"),
                )
            return subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                **who,
            )
        finally:
            if as_root:
                kill_user(STOCK_PROBE_UID)


def _decode_local_gltf_uri(uri: str, base_dir: Path) -> str | None:
    """Percent-decode a local glTF URI once (UTF-8) and return a safe normalized relative path, or None."""
    from urllib.parse import unquote

    if not isinstance(uri, str) or not uri or uri.startswith(("data:", "/")) or "://" in uri:
        return None
    try:
        decoded = unquote(uri, encoding="utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    if not decoded or "\x00" in decoded or decoded.startswith("/") or "://" in decoded:
        return None
    rel = (base_dir / decoded).as_posix()
    if ".." in Path(rel).parts:
        return None
    return rel


def _gltf_companion_uris(gltf_path: Path, gltf_rel: str) -> set[str]:
    """Return safe relative companion paths referenced by buffers[].uri or images[].uri in a .gltf file."""
    out: set[str] = set()
    try:
        obj = json.loads(gltf_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return out
    if not isinstance(obj, dict):
        return out
    base_dir = Path(gltf_rel).parent
    for section in ("buffers", "images"):
        items = obj.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            uri = item.get("uri")
            rel = _decode_local_gltf_uri(uri, base_dir) if isinstance(uri, str) else None
            if rel is not None:
                out.add(rel)
    return out


_STOCK_DECOMPRESS_GD = '''extends SceneTree
func _init():
	var args = OS.get_cmdline_user_args()
	if args.size() < 2:
		quit(2)
		return
	var path = args[0]
	var mode = int(args[1])
	var f = FileAccess.open_compressed(path, FileAccess.READ, mode)
	if f == null:
		print("DECOMP_OPEN_FAIL")
		quit(1)
		return
	var data = f.get_buffer(16 * 1024 * 1024)
	f.close()
	var hc = HashingContext.new()
	hc.start(HashingContext.HASH_SHA256)
	hc.update(data)
	print("DECOMP_OK len=%d sha256=%s" % [data.size(), hc.finish().hex_encode()])
	quit(0)
'''


_STOCK_DECRYPT_GD = '''extends SceneTree
func _init():
	var args = OS.get_cmdline_user_args()
	if args.size() < 2:
		quit(2)
		return
	var path = args[0]
	var pw = args[1]
	var f = FileAccess.open_encrypted_with_pass(path, FileAccess.READ, pw)
	if f == null:
		print("DECRYPT_OPEN_FAIL")
		quit(1)
		return
	var data = f.get_buffer(16 * 1024 * 1024)
	f.close()
	var hc = HashingContext.new()
	hc.start(HashingContext.HASH_SHA256)
	hc.update(data)
	print("DECRYPT_OK len=%d sha256=%s" % [data.size(), hc.finish().hex_encode()])
	quit(0)
'''


def _all_gltf_companions(files: dict[str, Path]) -> set[str]:
    """Collect all companion paths referenced by any .gltf file present in `files`."""
    out: set[str] = set()
    for rel, path in files.items():
        if not rel.startswith(("user://", "deleted://", "import_product://")) and rel.lower().endswith(".gltf"):
            try:
                out |= _gltf_companion_uris(path, rel)
            except (OSError, ValueError, RecursionError):
                pass
    return out


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def _file_sha256(path: Path) -> str | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            os.close(fd)
            return None
        h = hashlib.sha256()
        with os.fdopen(fd, "rb") as f:
            fd = -1
            while chunk := f.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return None


def _validate_gltf_asset_version(parsed: object) -> bool:
    """Validate that a glTF 2.0 JSON root declares asset.version as the exact string '2.0'."""
    if not isinstance(parsed, dict):
        return False
    asset = parsed.get("asset")
    return isinstance(asset, dict) and type(asset.get("version")) is str and asset.get("version") == "2.0"


def _load_gltf_buffer_bytes(
    buf_obj: dict, *, base_dir: Path | None, bin_chunk: bytes | None
) -> bytes | None:
    import base64

    uri = buf_obj.get("uri")
    if uri is None:
        return bin_chunk
    if not isinstance(uri, str) or not uri:
        return None
    if uri.startswith("data:"):
        comma = uri.find(",")
        if comma == -1 or ";base64" not in uri[:comma]:
            return None
        try:
            return base64.b64decode(uri[comma + 1 :], validate=False)
        except Exception:  # noqa: BLE001
            return None
    if base_dir is None:
        return None
    rel = _decode_local_gltf_uri(uri, Path("."))
    if rel is None:
        return None
    cand = base_dir / rel
    try:
        if cand.is_symlink() or not cand.is_file():
            return None
        return cand.read_bytes()
    except OSError:
        return None


def _validate_gltf_document(
    parsed: object, *, base_dir: Path | None, bin_chunk: bytes | None
) -> bool:
    """Validate glTF 2.0 buffers, bufferViews, POSITION min/max bounds, and TANGENT handedness safely (never raising)."""
    import math
    import struct

    MAX_ACCESSOR_COUNT = 1_000_000

    def _as_json_int(v: object) -> int | None:
        if type(v) is int:
            return v
        if type(v) is float and math.isfinite(v) and v.is_integer():
            return int(v)
        return None

    def _is_finite_num(v: object) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))

    try:
        if not _validate_gltf_asset_version(parsed):
            return False
        assert isinstance(parsed, dict)
        buffers = parsed.get("buffers")
        buffer_views = parsed.get("bufferViews")
        accessors = parsed.get("accessors")
        meshes = parsed.get("meshes")

        # 1. Validate buffers[] schema & declared byteLength (including GLB BIN chunk length + 0-3 zero pad bytes)
        buf_bytes_list: list[bytes] = []
        buf_declared_lens: list[int] = []
        if buffers is not None:
            if not isinstance(buffers, list):
                return False
            for bi, buf_obj in enumerate(buffers):
                if not isinstance(buf_obj, dict):
                    return False
                bl = _as_json_int(buf_obj.get("byteLength"))
                if bl is None or bl <= 0:
                    return False
                uri = buf_obj.get("uri")
                if uri is None:
                    if bi != 0 or bin_chunk is None:
                        return False
                    if len(bin_chunk) < bl or (len(bin_chunk) - bl) > 3:
                        return False
                    if any(b != 0 for b in bin_chunk[bl:]):
                        return False
                    raw_b = bin_chunk[:bl]
                else:
                    loaded = _load_gltf_buffer_bytes(buf_obj, base_dir=base_dir, bin_chunk=None)
                    if loaded is None or len(loaded) < bl:
                        return False
                    raw_b = loaded[:bl]
                buf_bytes_list.append(raw_b)
                buf_declared_lens.append(bl)

        # 2. Validate bufferViews[] bounds against declared buffer byteLengths
        norm_bvs: list[dict[str, int]] = []
        if buffer_views is not None:
            if not isinstance(buffer_views, list):
                return False
            for bv in buffer_views:
                if not isinstance(bv, dict):
                    return False
                b_idx = _as_json_int(bv.get("buffer"))
                bv_off = _as_json_int(bv.get("byteOffset", 0))
                bv_len = _as_json_int(bv.get("byteLength"))
                if (
                    b_idx is None
                    or bv_off is None
                    or bv_len is None
                    or b_idx < 0
                    or b_idx >= len(buf_declared_lens)
                    or bv_off < 0
                    or bv_len <= 0
                    or bv_off + bv_len > buf_declared_lens[b_idx]
                ):
                    return False
                nbv: dict[str, int] = {"buffer": b_idx, "byteOffset": bv_off, "byteLength": bv_len}
                if "byteStride" in bv:
                    bs = _as_json_int(bv["byteStride"])
                    if bs is None or bs < 4 or bs > 252 or (bs % 4) != 0:
                        return False
                    nbv["byteStride"] = bs
                norm_bvs.append(nbv)

        # 2b. Validate every accessor's schema (componentType, type, normalized, byteOffset, bounds & decoded min/max)
        comp_meta: dict[int, tuple[str, int, int | None, int | None]] = {
            5120: ("b", 1, -128, 127),
            5121: ("B", 1, 0, 255),
            5122: ("h", 2, -32768, 32767),
            5123: ("H", 2, 0, 65535),
            5125: ("I", 4, 0, 4294967295),
            5126: ("f", 4, None, None),
        }
        type_ncomp: dict[str, int] = {
            "SCALAR": 1,
            "VEC2": 2,
            "VEC3": 3,
            "VEC4": 4,
            "MAT2": 4,
            "MAT3": 9,
            "MAT4": 16,
        }
        mat_dims: dict[str, int] = {"MAT2": 2, "MAT3": 3, "MAT4": 4}

        def _decode_any_accessor(ac: dict) -> list[tuple[float | int, ...]] | None:
            ct = _as_json_int(ac.get("componentType"))
            ac_type = ac.get("type")
            count = _as_json_int(ac.get("count"))
            if ct is None or ct not in comp_meta or ac_type not in type_ncomp:
                return None
            if count is None or count <= 0 or count > MAX_ACCESSOR_COUNT:
                return None
            c_fmt, c_sz, _, _ = comp_meta[ct]
            ncomp = type_ncomp[ac_type]
            mdim = mat_dims.get(ac_type)
            if mdim is not None:
                col_bytes = mdim * c_sz
                col_stride = (col_bytes + 3) & ~3
                elem_bytes = (mdim - 1) * col_stride + col_bytes
                col_fmt = "<" + (c_fmt * mdim)
            else:
                col_stride = 0
                elem_bytes = c_sz * ncomp
                col_fmt = "<" + (c_fmt * ncomp)

            def _unpack_elem(buf: bytes, pos: int) -> tuple[float | int, ...] | None:
                if mdim is not None:
                    vals: list[float | int] = []
                    for ci in range(mdim):
                        vals.extend(struct.unpack_from(col_fmt, buf, pos + ci * col_stride))
                    tup = tuple(vals)
                else:
                    tup = struct.unpack_from(col_fmt, buf, pos)
                if ct == 5126 and not all(math.isfinite(float(x)) for x in tup):
                    return None
                return tup

            if "bufferView" in ac and ac.get("bufferView") is not None:
                bv_idx = _as_json_int(ac.get("bufferView"))
                if bv_idx is None or bv_idx < 0 or bv_idx >= len(norm_bvs):
                    return None
                bv = norm_bvs[bv_idx]
                b_idx = bv["buffer"]
                raw_buf = buf_bytes_list[b_idx]
                bv_off = bv["byteOffset"]
                bv_len = bv["byteLength"]
                bv_stride = bv.get("byteStride", elem_bytes)
                ac_off = _as_json_int(ac.get("byteOffset", 0))
                if ac_off is None or ac_off < 0 or (ac_off % c_sz) != 0 or bv_stride < elem_bytes:
                    return None
                if (bv_off + ac_off) % c_sz != 0:
                    return None
                if ac_off + (count - 1) * bv_stride + elem_bytes > bv_len:
                    return None
                start = bv_off + ac_off
                if start + (count - 1) * bv_stride + elem_bytes > len(raw_buf):
                    return None
                out: list[tuple[float | int, ...]] = []
                for vi in range(count):
                    tup = _unpack_elem(raw_buf, start + vi * bv_stride)
                    if tup is None:
                        return None
                    out.append(tup)
            else:
                if "byteOffset" in ac:
                    return None
                zero_v: float | int = 0.0 if ct == 5126 else 0
                out = [(zero_v,) * ncomp] * count

            sparse = ac.get("sparse")
            if sparse is not None:
                if not isinstance(sparse, dict):
                    return None
                scount = _as_json_int(sparse.get("count"))
                s_idx_d = sparse.get("indices")
                s_val_d = sparse.get("values")
                if (
                    scount is None
                    or scount <= 0
                    or scount > count
                    or not isinstance(s_idx_d, dict)
                    or not isinstance(s_val_d, dict)
                    or not norm_bvs
                ):
                    return None
                ibv_i = _as_json_int(s_idx_d.get("bufferView"))
                vbv_i = _as_json_int(s_val_d.get("bufferView"))
                ict = _as_json_int(s_idx_d.get("componentType"))
                i_ac_off = _as_json_int(s_idx_d.get("byteOffset", 0))
                v_ac_off = _as_json_int(s_val_d.get("byteOffset", 0))
                fmt_map = {5121: ("<B", 1), 5123: ("<H", 2), 5125: ("<I", 4)}
                if (
                    ibv_i is None
                    or vbv_i is None
                    or i_ac_off is None
                    or v_ac_off is None
                    or i_ac_off < 0
                    or v_ac_off < 0
                    or ict is None
                    or ict not in fmt_map
                    or ibv_i < 0
                    or ibv_i >= len(norm_bvs)
                    or vbv_i < 0
                    or vbv_i >= len(norm_bvs)
                ):
                    return None
                ibv, vbv = norm_bvs[ibv_i], norm_bvs[vbv_i]
                if "byteStride" in ibv or "byteStride" in vbv:
                    return None
                ifmt, isz = fmt_map[ict]
                if (i_ac_off % isz) != 0 or (v_ac_off % c_sz) != 0:
                    return None
                if i_ac_off + scount * isz > ibv["byteLength"] or v_ac_off + scount * elem_bytes > vbv["byteLength"]:
                    return None
                ibuf = buf_bytes_list[ibv["buffer"]]
                vbuf = buf_bytes_list[vbv["buffer"]]
                ioff = ibv["byteOffset"] + i_ac_off
                voff = vbv["byteOffset"] + v_ac_off
                if ioff + scount * isz > len(ibuf) or voff + scount * elem_bytes > len(vbuf):
                    return None
                prev_idx = -1
                for si in range(scount):
                    idx_v = struct.unpack_from(ifmt, ibuf, ioff + si * isz)[0]
                    if idx_v >= count or idx_v <= prev_idx:
                        return None
                    prev_idx = idx_v
                    tup = _unpack_elem(vbuf, voff + si * elem_bytes)
                    if tup is None:
                        return None
                    out[idx_v] = tup
            return out

        if accessors is not None:
            if not isinstance(accessors, list):
                return False
            for ac in accessors:
                if not isinstance(ac, dict):
                    return False
                ct = _as_json_int(ac.get("componentType"))
                ac_type = ac.get("type")
                count = _as_json_int(ac.get("count"))
                if ct is None or ct not in comp_meta or ac_type not in type_ncomp:
                    return False
                if count is None or count <= 0 or count > MAX_ACCESSOR_COUNT:
                    return False
                norm_flag = ac.get("normalized", False)
                if type(norm_flag) is not bool:
                    return False
                if norm_flag and ct not in (5120, 5121, 5122, 5123):
                    return False
                _, _, c_lo, c_hi = comp_meta[ct]
                ncomp = type_ncomp[ac_type]
                has_min = "min" in ac
                has_max = "max" in ac
                if has_min or has_max:
                    dmin_raw = ac.get("min")
                    dmax_raw = ac.get("max")
                    for b_present, b_raw in ((has_min, dmin_raw), (has_max, dmax_raw)):
                        if not b_present:
                            continue
                        if (
                            not isinstance(b_raw, list)
                            or len(b_raw) != ncomp
                            or not all(_is_finite_num(v) for v in b_raw)
                        ):
                            return False
                        if c_lo is not None and c_hi is not None:
                            for v in b_raw:
                                fv = float(v)
                                if not fv.is_integer() or fv < c_lo or fv > c_hi:
                                    return False
                    if has_min and has_max:
                        assert isinstance(dmin_raw, list) and isinstance(dmax_raw, list)
                        for k in range(ncomp):
                            if float(dmin_raw[k]) > float(dmax_raw[k]) + (1e-6 if ct == 5126 else 0.0):
                                return False
                    vals = _decode_any_accessor(ac)
                    if vals is None:
                        return False
                    for k in range(ncomp):
                        act_min_k = min(float(v[k]) for v in vals)
                        act_max_k = max(float(v[k]) for v in vals)
                        tol_k = max(1e-4, 1e-4 * max(abs(act_min_k), abs(act_max_k))) if ct == 5126 else 0.0
                        if has_min:
                            assert isinstance(dmin_raw, list)
                            if abs(float(dmin_raw[k]) - act_min_k) > tol_k:
                                return False
                        if has_max:
                            assert isinstance(dmax_raw, list)
                            if abs(float(dmax_raw[k]) - act_max_k) > tol_k:
                                return False

        # 2c. Validate glTF 2.0 animation samplers (time bounds, strictly increasing non-negative times, interpolation enum) and channels (valid sampler/target, unique (node, path))
        animations = parsed.get("animations")
        if animations is not None:
            if not isinstance(animations, list):
                return False
            nodes_list = parsed.get("nodes")
            valid_interps = {"LINEAR", "STEP", "CUBICSPLINE"}
            valid_paths = {"translation", "rotation", "scale", "weights"}
            for anim in animations:
                if not isinstance(anim, dict):
                    return False
                samplers = anim.get("samplers")
                if samplers is not None and not isinstance(samplers, list):
                    return False
                if isinstance(samplers, list):
                    if not isinstance(accessors, list):
                        return False
                    for smp in samplers:
                        if not isinstance(smp, dict):
                            return False
                        interp = smp.get("interpolation", "LINEAR")
                        if type(interp) is not str or interp not in valid_interps:
                            return False
                        inp = _as_json_int(smp.get("input"))
                        if inp is None or inp < 0 or inp >= len(accessors):
                            return False
                        iac = accessors[inp]
                        if (
                            not isinstance(iac, dict)
                            or iac.get("type") != "SCALAR"
                            or _as_json_int(iac.get("componentType")) != 5126
                            or "min" not in iac
                            or "max" not in iac
                        ):
                            return False
                        t_vals = _decode_any_accessor(iac)
                        if t_vals is None or not t_vals:
                            return False
                        times = [float(v[0]) for v in t_vals]
                        if any((not math.isfinite(t)) or t < 0.0 for t in times):
                            return False
                        if any(not (times[i] > times[i - 1]) for i in range(1, len(times))):
                            return False
                channels = anim.get("channels")
                if channels is not None:
                    if not isinstance(channels, list):
                        return False
                    seen_targets: set[tuple[int, str]] = set()
                    nsmp = len(samplers) if isinstance(samplers, list) else 0
                    for ch in channels:
                        if not isinstance(ch, dict):
                            return False
                        s_idx = _as_json_int(ch.get("sampler"))
                        if s_idx is None or s_idx < 0 or s_idx >= nsmp:
                            return False
                        tgt = ch.get("target")
                        if not isinstance(tgt, dict):
                            return False
                        tpath = tgt.get("path")
                        if type(tpath) is not str or tpath not in valid_paths:
                            return False
                        if "node" in tgt:
                            n_idx = _as_json_int(tgt.get("node"))
                            if (
                                n_idx is None
                                or not isinstance(nodes_list, list)
                                or n_idx < 0
                                or n_idx >= len(nodes_list)
                            ):
                                return False
                            key_np = (n_idx, tpath)
                            if key_np in seen_targets:
                                return False
                            seen_targets.add(key_np)

        if meshes is None:
            return True
        if not isinstance(meshes, list):
            return False
        if not meshes:
            return True
        if not isinstance(accessors, list):
            return False

        def _decode_vec_f32_accessor(ac: dict, ncomp: int) -> list[tuple[float, ...]] | None:
            want_type = f"VEC{ncomp}"
            if ac.get("type") != want_type or _as_json_int(ac.get("componentType")) != 5126:
                return None
            count = _as_json_int(ac.get("count"))
            if count is None or count <= 0 or count > MAX_ACCESSOR_COUNT:
                return None
            elem_bytes = 4 * ncomp
            fmt = "<" + ("f" * ncomp)
            if "bufferView" in ac and ac.get("bufferView") is not None:
                bv_idx = _as_json_int(ac.get("bufferView"))
                if bv_idx is None or bv_idx < 0 or bv_idx >= len(norm_bvs):
                    return None
                bv = norm_bvs[bv_idx]
                b_idx = bv["buffer"]
                raw_buf = buf_bytes_list[b_idx]
                bv_off = bv["byteOffset"]
                bv_len = bv["byteLength"]
                bv_stride = bv.get("byteStride", elem_bytes)
                ac_off = _as_json_int(ac.get("byteOffset", 0))
                if ac_off is None or ac_off < 0 or (ac_off % 4) != 0 or bv_stride < elem_bytes:
                    return None
                if ac_off + (count - 1) * bv_stride + elem_bytes > bv_len:
                    return None
                start = bv_off + ac_off
                if start + (count - 1) * bv_stride + elem_bytes > len(raw_buf):
                    return None
                out: list[tuple[float, ...]] = []
                for vi in range(count):
                    tup = struct.unpack_from(fmt, raw_buf, start + vi * bv_stride)
                    if not all(math.isfinite(x) for x in tup):
                        return None
                    out.append(tup)
            else:
                out = [(0.0,) * ncomp] * count

            sparse = ac.get("sparse")
            if sparse is not None:
                if not isinstance(sparse, dict):
                    return None
                scount = _as_json_int(sparse.get("count"))
                s_idx_d = sparse.get("indices")
                s_val_d = sparse.get("values")
                if (
                    scount is None
                    or scount <= 0
                    or scount > count
                    or not isinstance(s_idx_d, dict)
                    or not isinstance(s_val_d, dict)
                    or not norm_bvs
                ):
                    return None
                ibv_i = _as_json_int(s_idx_d.get("bufferView"))
                vbv_i = _as_json_int(s_val_d.get("bufferView"))
                ict = _as_json_int(s_idx_d.get("componentType"))
                i_ac_off = _as_json_int(s_idx_d.get("byteOffset", 0))
                v_ac_off = _as_json_int(s_val_d.get("byteOffset", 0))
                fmt_map = {5121: ("<B", 1), 5123: ("<H", 2), 5125: ("<I", 4)}
                if (
                    ibv_i is None
                    or vbv_i is None
                    or i_ac_off is None
                    or v_ac_off is None
                    or i_ac_off < 0
                    or v_ac_off < 0
                    or ict is None
                    or ict not in fmt_map
                    or ibv_i < 0
                    or ibv_i >= len(norm_bvs)
                    or vbv_i < 0
                    or vbv_i >= len(norm_bvs)
                ):
                    return None
                ibv, vbv = norm_bvs[ibv_i], norm_bvs[vbv_i]
                if "byteStride" in ibv or "byteStride" in vbv:
                    return None
                ifmt, isz = fmt_map[ict]
                if (i_ac_off % isz) != 0 or (v_ac_off % 4) != 0:
                    return None
                if i_ac_off + scount * isz > ibv["byteLength"] or v_ac_off + scount * elem_bytes > vbv["byteLength"]:
                    return None
                ibuf = buf_bytes_list[ibv["buffer"]]
                vbuf = buf_bytes_list[vbv["buffer"]]
                ioff = ibv["byteOffset"] + i_ac_off
                voff = vbv["byteOffset"] + v_ac_off
                if ioff + scount * isz > len(ibuf) or voff + scount * elem_bytes > len(vbuf):
                    return None
                prev_idx = -1
                for si in range(scount):
                    idx_v = struct.unpack_from(ifmt, ibuf, ioff + si * isz)[0]
                    if idx_v >= count or idx_v <= prev_idx:
                        return None
                    prev_idx = idx_v
                    tup = struct.unpack_from(fmt, vbuf, voff + si * elem_bytes)
                    if not all(math.isfinite(x) for x in tup):
                        return None
                    out[idx_v] = tup
            return out

        # 3. Validate POSITION bounds and TANGENT handedness on every mesh primitive
        for mesh in meshes:
            if not isinstance(mesh, dict):
                return False
            prims = mesh.get("primitives")
            if not isinstance(prims, list):
                continue
            for prim in prims:
                if not isinstance(prim, dict):
                    return False
                attrs = prim.get("attributes")
                if not isinstance(attrs, dict):
                    continue
                pos_count: int | None = None
                if "POSITION" in attrs:
                    p_idx = _as_json_int(attrs["POSITION"])
                    if p_idx is None or p_idx < 0 or p_idx >= len(accessors):
                        return False
                    ac = accessors[p_idx]
                    if not isinstance(ac, dict):
                        return False
                    amin = ac.get("min")
                    amax = ac.get("max")
                    if (
                        not isinstance(amin, list)
                        or not isinstance(amax, list)
                        or len(amin) != 3
                        or len(amax) != 3
                        or not all(_is_finite_num(v) for v in amin)
                        or not all(_is_finite_num(v) for v in amax)
                    ):
                        return False
                    dmin = [float(v) for v in amin]
                    dmax = [float(v) for v in amax]
                    if any(dmin[i] > dmax[i] + 1e-6 for i in range(3)):
                        return False
                    pts = _decode_vec_f32_accessor(ac, 3)
                    if pts is None:
                        return False
                    pos_count = len(pts)
                    act_min = [min(p[i] for p in pts) for i in range(3)]
                    act_max = [max(p[i] for p in pts) for i in range(3)]
                    for i in range(3):
                        tol = max(1e-4, 1e-4 * max(abs(act_min[i]), abs(act_max[i])))
                        if abs(dmin[i] - act_min[i]) > tol or abs(dmax[i] - act_max[i]) > tol:
                            return False
                if "NORMAL" in attrs:
                    n_idx = _as_json_int(attrs["NORMAL"])
                    if n_idx is None or n_idx < 0 or n_idx >= len(accessors):
                        return False
                    nac = accessors[n_idx]
                    if not isinstance(nac, dict):
                        return False
                    norms = _decode_vec_f32_accessor(nac, 3)
                    if norms is None:
                        return False
                    if pos_count is not None and len(norms) != pos_count:
                        return False
                    for nx, ny, nz in norms:
                        nmag = math.sqrt(nx * nx + ny * ny + nz * nz)
                        if abs(nmag - 1.0) > 0.05:
                            return False
                if "TANGENT" in attrs:
                    t_idx = _as_json_int(attrs["TANGENT"])
                    if t_idx is None or t_idx < 0 or t_idx >= len(accessors):
                        return False
                    tac = accessors[t_idx]
                    if not isinstance(tac, dict):
                        return False
                    tangs = _decode_vec_f32_accessor(tac, 4)
                    if tangs is None:
                        return False
                    if pos_count is not None and len(tangs) != pos_count:
                        return False
                    for tx, ty, tz, tw in tangs:
                        mag = math.sqrt(tx * tx + ty * ty + tz * tz)
                        if abs(mag - 1.0) > 0.05 or abs(abs(tw) - 1.0) > 1e-3:
                            return False
        return True
    except (TypeError, ValueError, KeyError, IndexError, struct.error, OverflowError):
        return False


def _validate_rsrc_container(path: Path) -> bool:
    """Validate Godot binary resource/scene container framing (RSRC closing trailer or RSCC compressed block framing)."""
    import struct

    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if len(raw) < 28:
        return False
    magic = raw[:4]
    if magic == b"RSRC":
        big_endian, use_real64 = struct.unpack_from("<II", raw, 4)
        if big_endian not in (0, 1) or use_real64 not in (0, 1):
            return False
        return raw[-4:] == b"RSRC"
    if magic == b"RSCC":
        comp_mode, block_size, read_total = struct.unpack_from("<III", raw, 4)
        if comp_mode not in (0, 1, 2, 3) or block_size == 0 or block_size > 16 * 1024 * 1024 or read_total == 0:
            return False
        bc = (read_total // block_size) + 1
        hdr_end = 16 + bc * 4
        if hdr_end + 4 > len(raw):
            return False
        csizes = struct.unpack_from(f"<{bc}I", raw, 16)
        return hdr_end + sum(csizes) + 4 == len(raw) and raw[-4:] == b"RSCC"
    return False


def _validate_gltf_json_file(path: Path) -> bool:
    """Validate a text .gltf JSON document's UTF-8 encoding, asset.version == '2.0', buffers, POSITION bounds, and TANGENT handedness."""
    try:
        parsed = json.loads(path.read_bytes().decode("utf-8", errors="strict"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return False
    return _validate_gltf_document(parsed, base_dir=path.parent, bin_chunk=None)


def _validate_glb_container(path: Path) -> bool:
    """Validate GLB v2 binary container header, strict UTF-8 JSON chunk + space padding, asset.version=='2.0', POSITION bounds, and chunk ordering."""
    import struct

    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if len(raw) < 20 or raw[:4] != b"glTF":
        return False
    version, total_len = struct.unpack_from("<II", raw, 4)
    if version != 2 or total_len != len(raw) or (total_len % 4) != 0:
        return False
    off = 12
    chunk_idx = 0
    seen_bin = False
    parsed_root: dict | None = None
    bin_chunk: bytes | None = None
    while off < total_len:
        if off + 8 > total_len:
            return False
        clen, ctype = struct.unpack_from("<II", raw, off)
        off += 8
        if (clen % 4) != 0 or off + clen > total_len:
            return False
        chunk = raw[off : off + clen]
        if chunk_idx == 0:
            if ctype != 0x4E4F534A or clen == 0:  # JSON
                return False
            # GLB 2.0 spec: JSON chunk must be strict UTF-8 JSON padded ONLY with ASCII space (0x20), never NUL
            if b"\x00" in chunk:
                return False
            try:
                decoded = chunk.decode("utf-8", errors="strict")
                parsed = json.loads(decoded)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
                return False
            if not _validate_gltf_asset_version(parsed):
                return False
            parsed_root = parsed
            # Trailing bytes after the closing '}' of the root JSON object must be valid JSON whitespace (e.g. \n + 0x20 pad)
            rbrace = chunk.rfind(b"}")
            if rbrace == -1 or any(b not in (0x20, 0x09, 0x0A, 0x0D) for b in chunk[rbrace + 1 :]):
                return False
        else:
            if ctype == 0x4E4F534A:  # Duplicate JSON chunk forbidden
                return False
            if ctype == 0x004E4942:  # BIN chunk must be chunk 1 and appear at most once
                if chunk_idx != 1 or seen_bin:
                    return False
                seen_bin = True
                bin_chunk = chunk
        off += clen
        chunk_idx += 1
    if not (chunk_idx >= 1 and off == total_len and parsed_root is not None):
        return False
    return _validate_gltf_document(parsed_root, base_dir=path.parent, bin_chunk=bin_chunk)


def _stock_semantic_dump(
    gold_bin: Path,
    artifact: Path,
    *,
    custom_script: str | None = None,
    companions: list[Path] | None = None,
    companion_root: Path | None = None,
    import_root: Path | None = None,
    extra_text_files: dict[str, str] | None = None,
    reject_errors: bool = False,
    timeout: float = 30.0,
) -> str | None:
    """Validate a binary .scn/.res/.glb/.gltf or imported product by loading it in unprivileged stock Godot."""
    if not _is_elf(gold_bin) or not artifact.is_file():
        return None
    suf_low = artifact.suffix.lower()
    if suf_low == ".glb" and not _validate_glb_container(artifact):
        return None
    if suf_low == ".gltf" and not _validate_gltf_json_file(artifact):
        return None
    if suf_low in (".res", ".scn") and not _validate_rsrc_container(artifact):
        return None
    tmp = _mk_stock_tmp("cross-inspect-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CrossInspect"\n')
        (proj / "inspect_artifact.gd").write_text(custom_script or _STOCK_INSPECT_GD)
        if extra_text_files:
            for erel, etxt in extra_text_files.items():
                ep = proj / erel
                ep.parent.mkdir(parents=True, exist_ok=True)
                ep.write_text(etxt, encoding="utf-8")
        suf = artifact.suffix.lower()
        if import_root is not None and import_root.is_dir():
            for cur_root, dirs, fnames in os.walk(import_root, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not (Path(cur_root) / d).is_symlink())
                for fn in sorted(fnames):
                    src_f = Path(cur_root) / fn
                    if src_f.is_file() and not src_f.is_symlink():
                        rel_p = src_f.relative_to(import_root)
                        if rel_p.as_posix() in ("project.godot", "inspect_artifact.gd"):
                            continue
                        dst_p = proj / rel_p
                        dst_p.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(src_f, dst_p)
            rel_art = artifact.relative_to(import_root).as_posix()
            target_arg = f"res://{rel_art}"
        else:
            if suf == ".gltf" and companion_root is not None and artifact.is_relative_to(companion_root):
                rel_art = artifact.relative_to(companion_root)
                dst_art = proj / rel_art
                dst_art.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(artifact, dst_art)
                target_arg = str(dst_art)
            else:
                target_name = artifact.name if suf == ".gltf" else f"artifact{suf}"
                shutil.copyfile(artifact, proj / target_name)
                target_arg = str(proj / target_name) if suf in (".glb", ".gltf") else f"res://{target_name}"
            if companions:
                for cp in companions:
                    if cp.is_file() and cp != artifact:
                        if companion_root is not None and cp.is_relative_to(companion_root):
                            dst_cp = proj / cp.relative_to(companion_root)
                            dst_cp.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(cp, dst_cp)
                        else:
                            shutil.copyfile(cp, proj / cp.name)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://inspect_artifact.gd", "--", target_arg],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        if reject_errors:
            combined_out = r.stderr + "\n" + r.stdout
            if any(tok in combined_out for tok in ("ERROR:", "SCRIPT ERROR:", "Parse Error", "LOAD_NULL")):
                return None
        prefix = ""
        if suf in (".res", ".scn"):
            try:
                magic = artifact.read_bytes()[:4]
            except OSError:
                magic = b""
            if magic in (b"RSCC", b"RSRC"):
                prefix = f"BIN_CONTAINER={magic.decode('ascii')}\n"
        return prefix + mask_terminal(r.stdout, str(proj), str(gold_bin), str(home))
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_STOCK_CANON_SAVE_GD = '''extends SceneTree
func _init():
	var args = OS.get_cmdline_user_args()
	if args.size() < 2:
		quit(2)
		return
	var res = ResourceLoader.load(args[0], "", ResourceLoader.CACHE_MODE_IGNORE)
	if res == null:
		print("LOAD_NULL")
		quit(1)
		return
	var err = ResourceSaver.save(res, args[1])
	if err != OK:
		print("SAVE_ERR=%d" % err)
		quit(1)
		return
	print("CANON_OK")
	quit(0)
'''


def _stock_canonical_text_save(
    gold_bin: Path,
    artifact: Path,
    *,
    timeout: float = 30.0,
) -> str | None:
    """Load a text .tres/.tscn in isolated stock Godot (rejecting errors) and resave canonically so stored defaults normalize."""
    if not _is_elf(gold_bin) or not artifact.is_file():
        return None
    suf = artifact.suffix.lower()
    if suf not in (".tres", ".tscn"):
        return None
    tmp = _mk_stock_tmp("cross-canon-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CrossCanon"\n')
        (proj / "canon_save.gd").write_text(_STOCK_CANON_SAVE_GD)
        in_name = f"input{suf}"
        out_name = f"canon{suf}"
        shutil.copyfile(artifact, proj / in_name)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://canon_save.gd", "--", f"res://{in_name}", f"res://{out_name}"],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        combined_out = r.stderr + "\n" + r.stdout
        if "CANON_OK" not in r.stdout or any(
            tok in combined_out for tok in ("ERROR:", "SCRIPT ERROR:", "Parse Error", "LOAD_NULL", "SAVE_ERR=")
        ):
            return None
        out_p = proj / out_name
        if not out_p.is_file():
            return None
        return out_p.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeDecodeError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _tres_stock_equivalent(
    gold_bin: Path | None,
    pa: Path,
    pb: Path,
    ps: Path,
    *,
    rel_tol: float,
    abs_tol: float,
) -> bool:
    """Accept semantically identical text .tres/.tscn files (e.g. explicitly serialized defaults) via isolated stock canonical resave."""
    if gold_bin is None or not _is_elf(gold_bin):
        return False
    suf = pa.suffix.lower()
    if suf not in (".tres", ".tscn") or ps.suffix.lower() != suf:
        return False
    expected_hdr = "[gd_resource" if suf == ".tres" else "[gd_scene"
    try:
        head = ps.read_bytes()[:4096].decode("utf-8", errors="strict").lstrip("\ufeff \t\r\n")
    except (OSError, UnicodeDecodeError):
        return False
    if not head.startswith(expected_hdr):
        return False
    cs = _stock_canonical_text_save(gold_bin, ps)
    if cs is None:
        return False
    ca = _stock_canonical_text_save(gold_bin, pa)
    if ca is not None and compare_text(ca, cs, tscn=True, rel_tol=rel_tol, abs_tol=abs_tol):
        return True
    if pb != pa:
        cb = _stock_canonical_text_save(gold_bin, pb)
        if cb is not None and compare_text(cb, cs, tscn=True, rel_tol=rel_tol, abs_tol=abs_tol):
            return True
    return False


def _validate_gcpf_framing(path: Path, expected_mode: int) -> bool:
    """Validate Godot FileAccessCompressed (GCPF) header, declared compression mode, block bounds, and GCPF footer."""
    import struct

    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if len(raw) < 20 or raw[:4] != b"GCPF" or raw[-4:] != b"GCPF":
        return False
    declared_mode, block_size, read_total = struct.unpack_from("<III", raw, 4)
    if declared_mode != expected_mode or block_size == 0:
        return False
    bc = (read_total // block_size) + 1
    table_end = 16 + bc * 4
    payload_end = len(raw) - 4
    if table_end > payload_end:
        return False
    csizes = struct.unpack_from(f"<{bc}I", raw, 16)
    total_compressed = sum(csizes)
    return table_end + total_compressed == payload_end


def _stock_verify_compressed_user(
    gold_bin: Path,
    artifact: Path,
    mode: int,
    *,
    timeout: float = 30.0,
) -> str | None:
    """Validate GCPF framing & mode, then decode in unprivileged stock Godot and return payload SHA-256."""
    if not _is_elf(gold_bin) or not artifact.is_file():
        return None
    if not _validate_gcpf_framing(artifact, mode):
        return None
    tmp = _mk_stock_tmp("cross-decomp-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CrossDecomp"\n')
        (proj / "decomp.gd").write_text(_STOCK_DECOMPRESS_GD)
        target = proj / "compressed.bin"
        shutil.copyfile(artifact, target)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://decomp.gd", "--", str(target), str(mode)],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        return mask_terminal(r.stdout, str(proj), str(gold_bin), str(home))
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_verify_encrypted_user(
    gold_bin: Path,
    artifact: Path,
    password: str,
    *,
    timeout: float = 30.0,
) -> str | None:
    """Decrypt a Godot FileAccess.open_encrypted_with_pass artifact in isolated stock Godot and return payload SHA-256."""
    if not _is_elf(gold_bin) or not artifact.is_file():
        return None
    tmp = _mk_stock_tmp("cross-decrypt-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CrossDecrypt"\n')
        (proj / "decrypt.gd").write_text(_STOCK_DECRYPT_GD)
        target = proj / "encrypted.bin"
        shutil.copyfile(artifact, target)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://decrypt.gd", "--", str(target), password],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        return mask_terminal(r.stdout, str(proj), str(gold_bin), str(home))
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


_STOCK_ZIP_VERIFY_GD = r'''extends SceneTree

func _init() -> void:
	var args = OS.get_cmdline_user_args()
	if args.size() < 1:
		quit(2)
		return
	var zr = ZIPReader.new()
	var err = zr.open(args[0])
	if err != OK:
		print("ZIP_OPEN_ERR=%d" % err)
		quit(1)
		return
	var files = Array(zr.get_files())
	files.sort()
	for f in files:
		var raw = zr.read_file(str(f))
		var hc = HashingContext.new()
		hc.start(HashingContext.HASH_SHA256)
		if not raw.is_empty():
			hc.update(raw)
		print("ZIP_ENTRY:%s:%d:%s" % [str(f), raw.size(), hc.finish().hex_encode()])
	zr.close()
	print("ZIP_OK")
	quit(0)
'''


def _stock_verify_zip(
    gold_bin: Path,
    artifact: Path,
    *,
    timeout: float = 30.0,
) -> str | None:
    """Verify a .zip archive is readable by stock Godot ZIPReader and return member digests."""
    if not _is_elf(gold_bin) or not artifact.is_file():
        return None
    tmp = _mk_stock_tmp("cross-zip-")
    try:
        home = tmp / "home"
        proj = tmp / "proj"
        home.mkdir()
        proj.mkdir()
        (proj / "project.godot").write_text('config_version=5\n[application]\nconfig/name="CrossZip"\n')
        (proj / "verify_zip.gd").write_text(_STOCK_ZIP_VERIFY_GD)
        target = proj / "archive.zip"
        shutil.copyfile(artifact, target)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--path", str(proj), "--script", "res://verify_zip.gd", "--", str(target)],
            tmp_root=tmp,
            cwd=proj,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        combined = r.stderr + "\n" + r.stdout
        if "ZIP_OK" not in r.stdout or any(tok in combined for tok in ("ERROR:", "SCRIPT ERROR:", "ZIP_OPEN_ERR=")):
            return None
        return mask_terminal(r.stdout, str(proj), str(gold_bin), str(home))
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stock_launch_pack(gold_bin: Path, pck_path: Path, *, timeout: float = 30.0) -> str | None:
    """Launch a .pck archive with unprivileged, network-isolated stock Godot in an empty directory."""
    if not _is_elf(gold_bin) or not pck_path.is_file():
        return None
    tmp = _mk_stock_tmp("cross-pck-")
    try:
        home = tmp / "home"
        empty = tmp / "empty"
        home.mkdir()
        empty.mkdir()
        pck_copy = tmp / "bundle.pck"
        shutil.copyfile(pck_path, pck_copy)
        r = _run_stock_isolated(
            gold_bin,
            ["--headless", "--quit", "--main-pack", str(pck_copy)],
            tmp_root=tmp,
            cwd=empty,
            home=home,
            timeout=timeout,
        )
        if r.returncode != 0:
            return None
        return mask_terminal(r.stdout, str(empty), str(gold_bin), str(home))
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@dataclass
class RunOutput:
    rc: int
    stdout: str
    stderr: str
    files: dict[str, Path]  # relative path -> private copy inside out_dir
    elapsed: float
    timed_out: bool = False
    deadline_clamped: bool = False
    pre_elapsed: float = 0.0
    main_elapsed: float = 0.0
    x11_delivered: bool = True
    has_pre: bool = False
    pre_stdout: str = ""
    pre_stderr: str = ""


def _is_user_exec(path: Path) -> bool:
    """Return True iff path exists and has the owner-executable permission bit set."""
    try:
        return bool(path.stat().st_mode & stat.S_IXUSR)
    except OSError:
        return False


def _copy_regular_nofollow(src: Path, dst: Path) -> bool:
    """Copy a regular file without following symlinks, without blocking on FIFOs, enforcing MAX_FILE_BYTES."""
    if "\x00" in str(src) or "\x00" in str(dst):
        return False
    try:
        if not stat.S_ISREG(src.lstat().st_mode):
            return False
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except (OSError, ValueError):
        return False
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE_BYTES:
            os.close(fd)
            return False
        is_exec = bool(st.st_mode & stat.S_IXUSR)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(fd, "rb") as rf, dst.open("wb") as wf:
            fd = -1
            shutil.copyfileobj(rf, wf, 1024 * 1024)
        os.chmod(dst, 0o700 if is_exec else 0o600)
        return True
    except OSError:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        return False


_USER_ROOT_SENTINEL = ".verifier_user_root"
_USER_FALLBACK_SKIP_EXTS = {".uid", ".cfg", ".log", ".lock", ".tmp"}


def _write_bounded_marker(marker_dir: Path, tag: str, payload: bytes) -> Path:
    """Write a bounded-length marker file so arbitrarily long logical keys never hit ENAMETOOLONG."""
    marker_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(tag.encode("utf-8", errors="replace")).hexdigest()[:32]
    mp = marker_dir / f"m_{digest}.marker"
    mp.write_bytes(payload)
    return mp


def _find_user_root_by_sentinel(root: Path) -> Path | None:
    """Locate a regular non-symlink .verifier_user_root sentinel strictly contained inside root."""
    if not root.is_dir() or root.is_symlink():
        return None
    try:
        root_res = root.resolve()
    except OSError:
        return None
    for cur_root, dirs, fnames in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(cur_root) / d).is_symlink())
        if _USER_ROOT_SENTINEL in fnames:
            cand = Path(cur_root) / _USER_ROOT_SENTINEL
            try:
                if not stat.S_ISREG(cand.lstat().st_mode):
                    continue
                cand_dir_res = cand.parent.resolve()
                cand_dir_res.relative_to(root_res)
                return cand.parent
            except (OSError, ValueError):
                continue
    return None


def _collect_new_files(
    work: Path,
    initial: dict[str, str] | set[str],
    dest: Path,
    *,
    family: str,
    mode: str,
    grade_av: bool = False,
    home: Path | None = None,
    collect_user: bool = False,
    allow_home_user_fallback: bool = False,
    collect_import_products: bool = False,
    collect_files: list[str] | None = None,
) -> dict[str, Path]:
    """Collect new, modified, and deleted project files, plus logical user:// and referenced .import products."""
    found: dict[str, Path] = {}
    proj_dest = dest / "proj"
    if collect_files is not None:
        for req_rel in collect_files:
            p = work / req_rel
            dst = proj_dest / req_rel
            if _copy_regular_nofollow(p, dst):
                found[req_rel] = dst
        return found

    work_user_root = _find_user_root_by_sentinel(work)
    work_user_subdir: Path | None = None
    if work_user_root is not None:
        try:
            if work_user_root.resolve() != work.resolve():
                work_user_subdir = work_user_root.resolve()
        except OSError:
            work_user_subdir = None

    present_rels: set[str] = set()
    for root, dirs, fnames in os.walk(work, followlinks=False):
        dirs[:] = [d for d in dirs if d != ".godot"]
        for fn in fnames:
            if fn == _USER_ROOT_SENTINEL:
                continue
            p = Path(root) / fn
            if work_user_subdir is not None:
                try:
                    p.parent.resolve().relative_to(work_user_subdir)
                    continue
                except (OSError, ValueError):
                    pass
            rel = str(p.relative_to(work))
            present_rels.add(rel)
            if isinstance(initial, dict):
                if rel in initial:
                    cur_sha = _file_sha256(p)
                    if cur_sha is None or cur_sha == initial[rel]:
                        continue
            elif rel in initial:
                continue
            suf = p.suffix.lower()
            # Skip auto-generated random .uid sidecars
            if suf == ".uid":
                continue
            dst = proj_dest / rel
            if _copy_regular_nofollow(p, dst):
                found[rel] = dst

    # Record deletions of pre-existing staged files
    if isinstance(initial, dict):
        for rel in sorted(initial):
            if rel not in present_rels and not rel.startswith(".godot/") and not rel.endswith(".uid"):
                marker = _write_bounded_marker(dest / "_deleted_", rel, b"DELETED")
                found[f"deleted://{rel}"] = marker

    # Collect imported products referenced by *.import sidecars keyed by (sidecar, role_idx, ext)
    # while preserving their relative hierarchy under proj_dest and accepting normalized .godot/ paths.
    if collect_import_products:
        referenced_rels: set[str] = set()
        referenced_dirs: set[Path] = set()
        promoted_proj_rels: set[str] = set()
        for rel, imp_path in sorted(found.items()):
            if not rel.endswith(".import"):
                continue
            try:
                imp_txt = imp_path.read_text(errors="replace")
            except OSError:
                continue
            dest_entries, _ = extract_import_dests(imp_txt)
            role_idx = 0
            for res_uri, norm_rel, is_cache in dest_entries:
                if norm_rel is None:
                    dangling_marker = _write_bounded_marker(
                        dest / "_dangling_import_", f"{rel}#{role_idx}:invalid:{res_uri}", b"DANGLING"
                    )
                    found[f"dangling_import://{rel}#{role_idx}.invalid"] = dangling_marker
                    role_idx += 1
                    continue
                prod_ext = Path(norm_rel).suffix.lower()
                prod_src = work / norm_rel
                if not is_cache:
                    # Non-cache destination (e.g. res://strings.en.translation) stays as an ordinary project file;
                    # flag only if the referenced target is missing or not a regular file.
                    try:
                        ok_proj = stat.S_ISREG(prod_src.lstat().st_mode)
                    except OSError:
                        ok_proj = False
                    if not ok_proj:
                        dangling_marker = _write_bounded_marker(
                            dest / "_dangling_import_", f"{rel}#{role_idx}:missing:{res_uri}", b"DANGLING"
                        )
                        found[f"dangling_import://{rel}#{role_idx}{prod_ext}"] = dangling_marker
                        role_idx += 1
                    continue
                referenced_rels.add(norm_rel)
                if norm_rel.startswith(".godot/"):
                    referenced_dirs.add(prod_src.parent)
                else:
                    # Remapped cache product stored outside .godot/ (e.g. res://cache/model.scn):
                    # promote to logical import_product:// and avoid double-counting as an ordinary project file.
                    promoted_proj_rels.add(norm_rel)
                prod_key = f"import_product://{rel}#{role_idx}{prod_ext}"
                prod_dst = proj_dest / norm_rel
                if _copy_regular_nofollow(prod_src, prod_dst):
                    found[prod_key] = prod_dst
                else:
                    dangling_marker = _write_bounded_marker(
                        dest / "_dangling_import_", f"{rel}#{role_idx}:missing:{res_uri}", b"DANGLING"
                    )
                    found[f"dangling_import://{rel}#{role_idx}{prod_ext}"] = dangling_marker
                role_idx += 1
        for prel in promoted_proj_rels:
            found.pop(prel, None)
        imported_dir = work / ".godot" / "imported"
        scan_roots: list[Path] = []
        if imported_dir.is_dir() and not imported_dir.is_symlink():
            scan_roots.append(imported_dir)
        for rdir in sorted(referenced_dirs):
            if (
                rdir.is_dir()
                and not rdir.is_symlink()
                and rdir != (work / ".godot")
                and not any(rdir == sr or sr in rdir.parents for sr in scan_roots)
            ):
                scan_roots.append(rdir)
        seen_unref: set[str] = set()
        for sroot in scan_roots:
            is_std_imported = sroot == imported_dir
            for cur_root, dirs, fnames in os.walk(sroot, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not (Path(cur_root) / d).is_symlink())
                for fn in sorted(fnames):
                    item = Path(cur_root) / fn
                    if item.is_symlink() or not item.is_file():
                        continue
                    rel_item = item.relative_to(work).as_posix()
                    if rel_item in referenced_rels or rel_item in seen_unref:
                        continue
                    suf_i = item.suffix.lower()
                    if suf_i == ".md5":
                        continue
                    if not is_std_imported and suf_i not in _IMPORT_PRODUCT_EXTS:
                        continue
                    seen_unref.add(rel_item)
                    unref_key = rel_item.removeprefix(".godot/imported/") if rel_item.startswith(".godot/imported/") else rel_item
                    unref_marker = _write_bounded_marker(dest / "_unref_import_", rel_item, b"UNREFERENCED")
                    found[f"unreferenced_import://{unref_key}"] = unref_marker

    def _collect_from_user_root(u_root: Path, *, strip_single_app_dir: bool = False) -> bool:
        collected_pairs: list[tuple[Path, Path]] = []
        for cur_root, dirs, fnames in os.walk(u_root, followlinks=False):
            dirs[:] = [d for d in dirs if d not in _USER_SKIP_DIRS]
            for fn in fnames:
                if fn == _USER_ROOT_SENTINEL:
                    continue
                p = Path(cur_root) / fn
                suf = p.suffix.lower()
                if suf == ".uid":
                    continue
                if not collect_user and suf not in _USER_ARTIFACT_EXTS:
                    continue
                collected_pairs.append((p, p.relative_to(u_root)))
        if not collected_pairs:
            return False
        strip_prefix: str | None = None
        if strip_single_app_dir:
            first_parts = {rel_p.parts[0] for _, rel_p in collected_pairs if len(rel_p.parts) >= 2}
            if len(first_parts) == 1 and all(len(rel_p.parts) >= 2 for _, rel_p in collected_pairs):
                strip_prefix = next(iter(first_parts))
        any_copied = False
        for p, rel_p in collected_pairs:
            eff_rel = Path(*rel_p.parts[1:]) if strip_prefix is not None else rel_p
            rel_u = eff_rel.as_posix()
            key = f"user://{rel_u}"
            dst = dest / "_user_" / eff_rel
            if _copy_regular_nofollow(p, dst):
                found[key] = dst
                any_copied = True
        return any_copied

    user_collected = False
    if home is not None and home.is_dir() and not home.is_symlink():
        sentinel_root = _find_user_root_by_sentinel(home)
        if sentinel_root is not None:
            user_collected = _collect_from_user_root(sentinel_root, strip_single_app_dir=False)
        else:
            userdata_root = home / ".local/share/godot/app_userdata"
            if userdata_root.is_dir() and not userdata_root.is_symlink():
                user_collected = _collect_from_user_root(userdata_root, strip_single_app_dir=True)
            if not user_collected and (collect_user or allow_home_user_fallback):
                # Fallback for clean-room engines storing user:// under an alternate directory inside fresh HOME
                # (restricted to cases that actually use user:// so unrelated scratch/config files in HOME are never misgraded).
                cfg_godot = (home / ".config" / "godot").resolve()
                fallback_files: list[Path] = []
                for cur_root, dirs, fnames in os.walk(home, followlinks=False):
                    cur_p = Path(cur_root)
                    pruned: list[str] = []
                    for d in dirs:
                        if d in _USER_SKIP_DIRS or d == ".cache":
                            continue
                        try:
                            if (cur_p / d).resolve() == cfg_godot:
                                continue
                        except OSError:
                            continue
                        pruned.append(d)
                    dirs[:] = pruned
                    for fn in fnames:
                        if fn == _USER_ROOT_SENTINEL:
                            continue
                        p = cur_p / fn
                        suf = p.suffix.lower()
                        if suf in _USER_FALLBACK_SKIP_EXTS:
                            continue
                        if not collect_user and suf not in _USER_ARTIFACT_EXTS:
                            continue
                        try:
                            if not stat.S_ISREG(p.lstat().st_mode):
                                continue
                        except OSError:
                            continue
                        fallback_files.append(p)
                if fallback_files:
                    parent_strs = [str(p.parent) for p in fallback_files]
                    common_dir = Path(os.path.commonpath(parent_strs))
                    try:
                        common_dir.resolve().relative_to(home.resolve())
                    except (OSError, ValueError):
                        common_dir = home
                    for p in fallback_files:
                        eff_rel = p.relative_to(common_dir)
                        rel_u = eff_rel.as_posix()
                        key = f"user://{rel_u}"
                        dst = dest / "_user_" / eff_rel
                        if _copy_regular_nofollow(p, dst):
                            found[key] = dst
                            user_collected = True
    if not user_collected and work_user_root is not None:
        _collect_from_user_root(work_user_root, strip_single_app_dir=False)
    return found


def _stage_case(
    case: dict,
    work: Path,
    data: Path,
    seed_files: dict[str, Path] | None = None,
    gdsuite_sentinel: tuple[int, int, int] | None = None,
) -> tuple[list[str], dict[str, str]]:
    work.mkdir(parents=True, exist_ok=True)
    initial: dict[str, str] = {}
    if case["mode"] == "gdsuite":
        shutil.copytree(data / "gdsuite", work, dirs_exist_ok=True)
        nested_pg = work / "scripts/project.godot"
        if nested_pg.exists():
            nested_pg.unlink()
        script_rel = case["script_rel"]
        if gdsuite_sentinel is not None and "/features/" in script_rel:
            sp = work / "scripts" / script_rel
            if sp.is_file():
                a, b, c = gdsuite_sentinel
                src = sp.read_text(encoding="utf-8", errors="replace")
                if not src.endswith("\n"):
                    src += "\n"
                src += f"\nconst _V_SENTINEL := {a} * {b} + {c}\n"
                sp.write_text(src, encoding="utf-8")
        for p in work.rglob("*"):
            if p.is_file() and not p.is_symlink():
                sha = _file_sha256(p)
                if sha is not None:
                    initial[str(p.relative_to(work))] = sha
        args = [
            "--headless", "--quit", "--path", str(work),
            "--script", "res://runner.gd", "--", f"res://scripts/{script_rel}",
        ]
        return args, initial

    for rel, content in case.get("files", {}).items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str) and content.startswith("base64:"):
            import base64

            raw = base64.b64decode(content[7:])
            p.write_bytes(raw)
        else:
            p.write_text(content)
        sha = _file_sha256(p)
        if sha is not None:
            initial[rel] = sha
    if seed_files:
        for rel, src_path in seed_files.items():
            p = work / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_path, p)
            sha = _file_sha256(p)
            if sha is not None:
                initial[rel] = sha
    args = [a.replace("{WORK}", str(work)) for a in case["args"]]
    return args, initial


def _read_capped(stream, limit: int, out_buf: list[bytes]) -> None:
    """Drain stream incrementally via read1/os.read so bytes written before EOF are never lost to inherited pipe holders."""
    total = 0
    read1 = getattr(stream, "read1", None)
    try:
        while True:
            chunk = read1(65536) if read1 is not None else stream.read(65536)
            if not chunk:
                break
            if total < limit:
                take = chunk[: limit - total]
                out_buf.append(take)
                total += len(take)
    except (OSError, ValueError):
        pass


def _drive_x11_actions(
    display: str,
    actions: list[str],
    stop_evt: threading.Event,
    status: dict[str, bool],
    proc_pid: int | None = None,
    work_dir: Path | None = None,
    capture_dir: Path | None = None,
    captured_files: dict[str, Path] | None = None,
) -> None:
    """Inject real X11 window focus, pointer, keyboard, and swapchain-capture events into a running game window."""
    xenv = {"PATH": "/usr/bin:/bin", "DISPLAY": display, "LC_ALL": "C"}

    def _find_visible_window(max_wait: float, pid_grace_s: float = 4.0) -> str:
        t_start = time.monotonic()
        deadline = t_start + max_wait
        pid_grace = t_start + min(pid_grace_s, max_wait)
        while not stop_evt.is_set() and time.monotonic() < deadline:
            ids: list[str] = []
            if proc_pid is not None:
                rp = subprocess.run(
                    ["xdotool", "search", "--onlyvisible", "--pid", str(proc_pid)],
                    env=xenv, capture_output=True, text=True, timeout=5, check=False,
                )
                ids = [line.strip() for line in rp.stdout.splitlines() if line.strip()]
            if not ids and (proc_pid is None or time.monotonic() >= pid_grace):
                r = subprocess.run(
                    ["xdotool", "search", "--onlyvisible", "--name", "."],
                    env=xenv, capture_output=True, text=True, timeout=5, check=False,
                )
                ids = [line.strip() for line in r.stdout.splitlines() if line.strip()]
            if ids:
                return ids[-1]
            stop_evt.wait(0.15)
        return ""

    def _focus_or_refresh(cur_wid: str) -> str:
        wid = cur_wid
        for _attempt in range(3):
            if stop_evt.is_set():
                return ""
            if wid:
                foc_rc = subprocess.run(
                    ["xdotool", "windowfocus", "--sync", wid],
                    env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
                ).returncode
                if foc_rc == 0:
                    return wid
            wid = _find_visible_window(3.0, pid_grace_s=1.0)
            if not wid:
                return ""
        return ""

    # Process any leading wait_file readiness handshakes BEFORE selecting and focusing the game window
    idx_act = 0
    had_leading_wait = False
    while idx_act < len(actions):
        parts0 = actions[idx_act].split()
        if len(parts0) == 2 and parts0[0] == "wait_file" and work_dir is not None:
            had_leading_wait = True
            marker_p = work_dir / Path(parts0[1]).name
            w_deadline = time.monotonic() + 45.0
            while not stop_evt.is_set() and time.monotonic() < w_deadline:
                if marker_p.is_file():
                    break
                stop_evt.wait(0.05)
            if stop_evt.is_set() or not marker_p.is_file():
                status["events_sent"] = False
                return
            idx_act += 1
            continue
        break

    win_id = _find_visible_window(30.0, pid_grace_s=1.0 if had_leading_wait else 3.0)
    if not win_id or stop_evt.is_set():
        return
    status["window_mapped"] = True
    # Give the engine a brief moment to settle focus after window mapping / readiness
    stop_evt.wait(0.15 if had_leading_wait else 0.8)
    if stop_evt.is_set():
        return
    win_id = _focus_or_refresh(win_id)
    if not win_id:
        return
    delivered_any = False
    for act in actions[idx_act:]:
        if stop_evt.is_set():
            break
        parts = act.split()
        if not parts:
            continue
        op = parts[0]
        if op == "sleep":
            stop_evt.wait(float(parts[1]))
        elif op == "wait_file" and len(parts) == 2 and work_dir is not None:
            marker_p = work_dir / Path(parts[1]).name
            w_deadline = time.monotonic() + 45.0
            while not stop_evt.is_set() and time.monotonic() < w_deadline:
                if marker_p.is_file():
                    break
                stop_evt.wait(0.05)
            if stop_evt.is_set() or not marker_p.is_file():
                status["events_sent"] = False
                return
            fresh_wid = _find_visible_window(2.0, pid_grace_s=0.5)
            if fresh_wid and fresh_wid != win_id:
                win_id = _focus_or_refresh(fresh_wid) or fresh_wid
        elif op == "capture" and len(parts) == 2 and capture_dir is not None and captured_files is not None:
            fname = Path(parts[1]).name
            cap_root = capture_dir / "__x11_captures"
            cap_root.mkdir(parents=True, exist_ok=True)
            dst = cap_root / fname
            rc = subprocess.run(
                ["import", "-window", win_id, str(dst)],
                env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
            ).returncode
            if rc != 0:
                fresh_wid = _find_visible_window(2.0, pid_grace_s=0.5)
                if fresh_wid:
                    win_id = fresh_wid
                    rc = subprocess.run(
                        ["import", "-window", win_id, str(dst)],
                        env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
                    ).returncode
            if rc == 0 and dst.is_file() and dst.stat().st_size > 0:
                captured_files[f"x11://{fname}"] = dst
                delivered_any = True
        elif op == "click" and len(parts) == 3:
            rc = subprocess.run(
                ["xdotool", "mousemove", "--window", win_id, parts[1], parts[2], "click", "1"],
                env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
            ).returncode
            if rc != 0:
                fresh_wid = _focus_or_refresh("")
                if fresh_wid:
                    win_id = fresh_wid
                    rc = subprocess.run(
                        ["xdotool", "mousemove", "--window", win_id, parts[1], parts[2], "click", "1"],
                        env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
                    ).returncode
            if rc == 0:
                delivered_any = True
        elif op == "type":
            txt = act[len("type ") :]
            rc = subprocess.run(
                ["xdotool", "type", "--delay", "40", txt],
                env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
            ).returncode
            if rc == 0:
                delivered_any = True
        elif op == "key" and len(parts) >= 2:
            rc = subprocess.run(
                ["xdotool", "key", "--delay", "40", *parts[1:]],
                env=xenv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
            ).returncode
            if rc == 0:
                delivered_any = True
    status["events_sent"] = delivered_any


def _case_mentions_user_uri(case: dict) -> bool:
    """Return True if a case's staged text files or CLI args reference user://."""
    if any("user://" in str(a) for a in case.get("args", [])) or any("user://" in str(a) for a in case.get("pre_args", [])):
        return True
    return any(isinstance(v, str) and "user://" in v for v in case.get("files", {}).values())


def _run_one(
    binary: Path,
    case: dict,
    data: Path,
    work: Path,
    home: Path,
    out_dir: Path,
    *,
    uid: int | None,
    use_netns: bool,
    wrap_setarch: list[str],
    display: str | None,
    timeout: float,
    pre_timeout: float | None = None,
    hard_deadline: float | None = None,
    seed_files: dict[str, Path] | None = None,
    x11_token: str = "",
    gdsuite_sentinel: tuple[int, int, int] | None = None,
    allow_exec_fail: bool = False,
) -> RunOutput:
    tmpdir = home.parent / f"{home.name}_tmp"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(tmpdir, ignore_errors=True)
    shutil.rmtree(out_dir, ignore_errors=True)
    home.mkdir(parents=True, exist_ok=True)
    tmpdir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    args, initial = _stage_case(case, work, data, seed_files=seed_files, gdsuite_sentinel=gdsuite_sentinel)
    if uid is not None:
        subprocess.run(["chown", "-R", f"{uid}:{uid}", str(work), str(home), str(tmpdir)], check=True)
        os.chmod(work, 0o700)
        os.chmod(home, 0o700)
        os.chmod(tmpdir, 0o700)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(tmpdir),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        "GALLIUM_DRIVER": "llvmpipe",
        "LP_NUM_THREADS": "1",
        "VK_LOADER_DRIVERS_SELECT": "*lvp*",
        "GODOT_SILENCE_ROOT_WARNING": "1",
    }
    if display:
        env["DISPLAY"] = display

    cmd_prefix: list[str] = []
    if uid is not None and use_netns:
        cmd_prefix.extend(NETNS)
    cmd_prefix.extend(wrap_setarch)
    cmd_prefix.append(str(binary))

    who = {"user": uid, "group": uid, "extra_groups": []} if uid is not None else {}

    def _exec_step(
        step_args: list[str],
        step_timeout: float,
        x11_actions: list[str] | None = None,
    ) -> tuple[int, bytes, bytes, bool, bool]:
        timed_out = [False]
        stop_evt = threading.Event()
        x11_status = {"window_mapped": False, "events_sent": False}
        try:
            proc = subprocess.Popen(
                [*cmd_prefix, *step_args],
                cwd=work,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                **who,
            )
        except OSError as exc:
            if (
                allow_exec_fail
                and len(cmd_prefix) == 1
                and exc.errno in (errno.ENOEXEC, errno.ENOENT, errno.EACCES, errno.EISDIR, errno.ENOTDIR)
            ):
                return 126, b"", f"exec failed: {exc}\n".encode("utf-8", errors="replace"), False, False, {}
            raise
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        assert proc.stdout is not None and proc.stderr is not None
        t_out = threading.Thread(target=_read_capped, args=(proc.stdout, MAX_OUTPUT_BYTES, out_chunks), daemon=True)
        t_err = threading.Thread(target=_read_capped, args=(proc.stderr, MAX_OUTPUT_BYTES, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
        x11_captured: dict[str, Path] = {}
        t_x11: threading.Thread | None = None
        if x11_actions and display:
            rendered_actions = [a.replace("{X11_TOKEN}", x11_token) for a in x11_actions]
            t_x11 = threading.Thread(
                target=_drive_x11_actions,
                args=(display, rendered_actions, stop_evt, x11_status, proc.pid, work, out_dir, x11_captured),
                daemon=True,
            )
            t_x11.start()

        def _kill_descendants() -> None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.kill()
            except OSError:
                pass
            if uid is not None:
                kill_user(uid)

        state_lock = threading.Lock()
        completed = [False]

        def _on_timeout() -> None:
            with state_lock:
                if completed[0]:
                    return
                timed_out[0] = True
            stop_evt.set()
            _kill_descendants()

        timer = threading.Timer(max(0.01, step_timeout), _on_timeout)
        timer.start()
        try:
            step_rc = proc.wait()
        finally:
            # Record completion and disarm the invocation timer atomically so bounded cleanup
            # (stream draining / descendant reaping) can never retroactively mark a finished run timed out.
            with state_lock:
                completed[0] = True
            timer.cancel()
            stop_evt.set()
            drain_deadline = time.monotonic() + 2.5
            if hard_deadline is not None:
                drain_deadline = min(drain_deadline, hard_deadline)
            t_out.join(timeout=min(0.25, max(0.0, drain_deadline - time.monotonic())))
            t_err.join(timeout=min(0.1, max(0.0, drain_deadline - time.monotonic())))
            if t_out.is_alive() or t_err.is_alive() or uid is not None:
                _kill_descendants()
                t_out.join(timeout=min(1.5, max(0.15, drain_deadline - time.monotonic())))
                t_err.join(timeout=min(1.0, max(0.15, drain_deadline - time.monotonic())))
            if t_out.is_alive():
                try:
                    proc.stdout.close()
                except OSError:
                    pass
                t_out.join(timeout=0.5)
            if t_err.is_alive():
                try:
                    proc.stderr.close()
                except OSError:
                    pass
                t_err.join(timeout=0.5)
            if t_x11 is not None:
                t_x11.join(timeout=5)
        x11_ok = True if not (x11_actions and display) else (x11_status["window_mapped"] and x11_status["events_sent"])
        return step_rc, b"".join(list(out_chunks)), b"".join(list(err_chunks)), timed_out[0], x11_ok, x11_captured

    t0 = time.monotonic()
    pre_elapsed = 0.0
    pre_args = [a.replace("{WORK}", str(work)) for a in case.get("pre_args", [])]
    grade_av = bool(case.get("grade_av", False))
    collect_user = bool(case.get("collect_user", False))
    allow_home_user_fallback = collect_user or _case_mentions_user_uri(case)
    collect_import_products = bool(case.get("collect_import_products", False))
    collect_files = case.get("collect_files")
    pre_import_files: dict[str, Path] = {}
    has_pre = False
    pre_stdout_s = ""
    pre_stderr_s = ""
    try:
        if pre_args:
            t_pre = time.monotonic()
            pre_lim = pre_timeout if pre_timeout is not None else timeout
            pre_clamped = False
            if hard_deadline is not None:
                rem_pre = hard_deadline - t_pre
                if rem_pre <= 0.0:
                    return RunOutput(-1, "", "", {}, 0.0, True, deadline_clamped=True, pre_elapsed=0.0, main_elapsed=0.0)
                if rem_pre < pre_lim:
                    pre_lim = rem_pre
                    pre_clamped = True
            pre_rc, pre_out, pre_err, pre_to, _, _ = _exec_step(pre_args, pre_lim)
            pre_elapsed = time.monotonic() - t_pre
            if pre_to:
                return RunOutput(
                    -1, "", "", {}, time.monotonic() - t0, True,
                    deadline_clamped=pre_clamped, pre_elapsed=pre_elapsed, main_elapsed=0.0,
                )
            has_pre = True
            pre_stdout_s = pre_out.decode("utf-8", errors="replace")
            pre_stderr_s = pre_err.decode("utf-8", errors="replace")
            if pre_rc != 0:
                files = _collect_new_files(
                    work, initial, out_dir, family=case["family"], mode=case["mode"],
                    grade_av=grade_av, home=home, collect_user=collect_user,
                    allow_home_user_fallback=allow_home_user_fallback,
                    collect_import_products=collect_import_products,
                    collect_files=collect_files,
                )
                return RunOutput(
                    pre_rc,
                    pre_stdout_s,
                    pre_stderr_s,
                    files,
                    time.monotonic() - t0,
                    False,
                    pre_elapsed=pre_elapsed,
                    main_elapsed=0.0,
                    has_pre=True,
                    pre_stdout=pre_stdout_s,
                    pre_stderr=pre_stderr_s,
                )
            # Snapshot standalone --import sidecars, referenced cache products, AND non-cache import destinations
            # (e.g. csv_translation .translation outputs) BEFORE running playback/verification.
            if collect_import_products:
                pre_snap = _collect_new_files(
                    work, initial, out_dir / "_pre_import", family=case["family"], mode=case["mode"],
                    grade_av=grade_av, home=home, collect_user=False,
                    allow_home_user_fallback=False,
                    collect_import_products=True, collect_files=None,
                )
                pre_noncache_targets: set[str] = set()
                for pk, pp in pre_snap.items():
                    if pk.endswith(".import"):
                        try:
                            dests, _ = extract_import_dests(pp.read_text(errors="replace"))
                            for _, nr, is_cache in dests:
                                if nr is not None and not is_cache:
                                    pre_noncache_targets.add(nr)
                        except OSError:
                            pass
                for pk, pp in pre_snap.items():
                    if (
                        pk.endswith(".import")
                        or pk.startswith(("import_product://", "dangling_import://", "unreferenced_import://"))
                        or pk in pre_noncache_targets
                    ):
                        pre_import_files[f"pre_import::{pk}"] = pp

        t_main = time.monotonic()
        main_lim = timeout
        main_clamped = False
        if hard_deadline is not None:
            rem_main = hard_deadline - t_main
            if rem_main <= 0.0:
                return RunOutput(
                    -1, "", "", {}, time.monotonic() - t0, True,
                    deadline_clamped=True, pre_elapsed=pre_elapsed, main_elapsed=0.0, x11_delivered=False,
                    has_pre=has_pre, pre_stdout=pre_stdout_s, pre_stderr=pre_stderr_s,
                )
            if rem_main < main_lim:
                main_lim = rem_main
                main_clamped = True
        x11_actions = case.get("x11_actions") or None
        rc, out_b, err_b, step_to, x11_ok, x11_captured = _exec_step(args, main_lim, x11_actions=x11_actions)
        main_elapsed = time.monotonic() - t_main
        elapsed = time.monotonic() - t0
        if step_to:
            return RunOutput(
                -1, "", "", {}, elapsed, True,
                deadline_clamped=main_clamped, pre_elapsed=pre_elapsed, main_elapsed=main_elapsed, x11_delivered=False,
                has_pre=has_pre, pre_stdout=pre_stdout_s, pre_stderr=pre_stderr_s,
            )
        files = _collect_new_files(
            work, initial, out_dir, family=case["family"], mode=case["mode"],
            grade_av=grade_av, home=home, collect_user=collect_user,
            allow_home_user_fallback=allow_home_user_fallback,
            collect_import_products=collect_import_products,
            collect_files=collect_files,
        )
        if pre_import_files:
            files.update(pre_import_files)
        files.update(x11_captured)
        return RunOutput(
            rc,
            out_b.decode("utf-8", errors="replace"),
            err_b.decode("utf-8", errors="replace"),
            files,
            elapsed,
            False,
            pre_elapsed=pre_elapsed,
            main_elapsed=main_elapsed,
            x11_delivered=x11_ok,
            has_pre=has_pre,
            pre_stdout=pre_stdout_s,
            pre_stderr=pre_stderr_s,
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _start_xvfb(disp_num: int) -> subprocess.Popen:
    disp = f":{disp_num}"
    sock = Path(f"/tmp/.X11-unix/X{disp_num}")
    lock = Path(f"/tmp/.X{disp_num}-lock")
    sock.unlink(missing_ok=True)
    lock.unlink(missing_ok=True)
    proc = subprocess.Popen(
        ["Xvfb", disp, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if sock.exists():
            break
        time.sleep(0.1)
    return proc


def _stop_xvfb(proc: subprocess.Popen | None, disp_num: int) -> None:
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    Path(f"/tmp/.X{disp_num}-lock").unlink(missing_ok=True)
    Path(f"/tmp/.X11-unix/X{disp_num}").unlink(missing_ok=True)


@dataclass
class GoldSpec:
    idx: int
    case: dict
    rc: int
    work_dir: str
    components: list[tuple[str, object]]
    unstable: int
    gold_comps: int
    elapsed_max: float
    a_dir: Path
    b_dir: Path
    pre_elapsed_max: float = 0.0
    main_elapsed_max: float = 0.0
    gold_bin: Path | None = None
    home_dir: str = ""
    cross_dumps: dict[str, tuple[str, str]] = field(default_factory=dict)
    pck_launch_dumps: dict[str, tuple[str, str]] = field(default_factory=dict)
    seed_files: dict[str, Path] = field(default_factory=dict)
    x11_token: str = ""
    gdsuite_sentinel: tuple[int, int, int] | None = None
    empty_visual_terminal_gate: bool = False
    empty_pre_terminal_gate: bool = False


def _check_gold_evidence(case: dict, ra: RunOutput, rb: RunOutput) -> str | None:
    """Validate explicit feature-success assertions on both reference runs before differential grading."""
    expect_rc = case.get("expect_rc")
    if expect_rc == "nonzero":
        if ra.rc == 0 or rb.rc == 0:
            return f"expected nonzero rc, got {ra.rc}/{rb.rc}"
    elif isinstance(expect_rc, int) and (ra.rc != expect_rc or rb.rc != expect_rc):
        return f"expected rc={expect_rc}, got {ra.rc}/{rb.rc}"

    for marker in case.get("require_stdout", []):
        if marker not in ra.stdout or marker not in rb.stdout:
            return f"missing required stdout marker {marker!r}"

    require_non_silent = bool(
        case.get(
            "require_non_silent_wav",
            (case["mode"].startswith("movie_") and (case["family"] == "audio_dsp" or case.get("grade_av"))),
        )
    )
    if require_non_silent:
        wavs = [p for rel, p in ra.files.items() if rel.lower().endswith(".wav")]
        if not wavs:
            return "missing required WAV output"
        for wp in wavs:
            vw = validate_wav(wp.read_bytes())
            if vw is None or not any(b != 0 for b in vw[3]):
                return f"invalid or silent reference WAV: {wp.name}"
    distinct_pair = case.get("require_distinct_captures")
    if isinstance(distinct_pair, list) and len(distinct_pair) == 2:
        k1, k2 = str(distinct_pair[0]), str(distinct_pair[1])
        if k1 not in ra.files or k2 not in ra.files or k1 not in rb.files or k2 not in rb.files:
            return f"missing required live X11 capture ({k1}, {k2})"
        if compare_png(ra.files[k1], ra.files[k2]):
            return f"live X11 captures {k1} and {k2} did not show visible scene motion"
    return None


def _available_sub_uids(primary_uid: int) -> list[int]:
    uids = [primary_uid]
    for u in SUB_WORKER_UIDS:
        if u == primary_uid:
            continue
        try:
            pwd.getpwuid(u)
            uids.append(u)
        except KeyError:
            pass
    return uids


def _xml_fast_equal(pa: Path, pb: Path) -> bool:
    """Fast-path byte-equality check for XML files, falling back to structural compare_xml."""
    try:
        if pa.read_bytes() == pb.read_bytes():
            return True
    except OSError:
        return False
    return compare_xml(pa, pb)


def _run_gold_case(
    idx: int,
    case: dict,
    gold_bin: Path,
    data: Path,
    run_root: Path,
    wrap_setarch: list[str],
    disp_slot: int,
    hard_deadline: float | None = None,
) -> GoldSpec | dict:
    cid = case["id"]
    fam = case["family"]
    rel_tol = float(case.get("rel_tol", 1e-5))
    abs_tol = float(case.get("abs_tol", 1e-9))
    needs_x = case["mode"] in ("movie_gl", "movie_vk", "editor_gui", "game_x11")
    disp_num = 100 + disp_slot
    disp = f":{disp_num}" if needs_x else None
    xvfb = _start_xvfb(disp_num) if needs_x else None

    gold_work = run_root / "gold_work" / f"c_{idx}"
    gold_home = run_root / "gold_home" / f"c_{idx}"
    gold_a_dir = run_root / f"c_{idx}_a"
    gold_b_dir = run_root / f"c_{idx}_b"
    seed_dir = run_root / f"c_{idx}_seed"
    try:
        default_gold_timeout = 240.0 if case["mode"] == "movie_vk" else 120.0
        gold_timeout = float(case.get("timeout_s", default_gold_timeout))
        seed_files: dict[str, Path] = {}
        seed_gen = case.get("seed_gold")
        if seed_gen and _is_elf(gold_bin):
            seed_work = run_root / "gold_seed_work" / f"c_{idx}"
            seed_home = run_root / "gold_seed_home" / f"c_{idx}"
            try:
                seed_out = _run_one(
                    gold_bin, seed_gen, data, seed_work, seed_home, seed_dir,
                    uid=None, use_netns=False, wrap_setarch=wrap_setarch, display=disp,
                    timeout=gold_timeout, pre_timeout=gold_timeout, hard_deadline=hard_deadline,
                )
                if seed_out.timed_out or seed_out.rc != 0:
                    return {
                        "id": cid, "family": fam, "graded": False, "reason": "seed_gold_failed",
                        "unstable": 1, "gold_comps": 1,
                    }
                for rel, path in seed_out.files.items():
                    if not rel.startswith("user://"):
                        seed_files[rel] = path
            finally:
                shutil.rmtree(seed_work, ignore_errors=True)
                shutil.rmtree(seed_home, ignore_errors=True)

        x11_token = (
            "".join(secrets.choice(_X11_TOKEN_ALPHABET) for _ in range(4))
            if case.get("x11_actions")
            else ""
        )
        gdsuite_sentinel = (
            (secrets.randbelow(89) + 11, secrets.randbelow(89) + 11, secrets.randbelow(900) + 100)
            if case.get("mode") == "gdsuite" and "/features/" in str(case.get("script_rel", ""))
            else None
        )
        last_fail: dict | None = None
        for _attempt in range(2):
            ra = _run_one(
                gold_bin, case, data, gold_work, gold_home, gold_a_dir,
                uid=None, use_netns=False, wrap_setarch=wrap_setarch, display=disp,
                timeout=gold_timeout, pre_timeout=gold_timeout, hard_deadline=hard_deadline,
                seed_files=seed_files or None,
                x11_token=x11_token, gdsuite_sentinel=gdsuite_sentinel,
            )
            rb = _run_one(
                gold_bin, case, data, gold_work, gold_home, gold_b_dir,
                uid=None, use_netns=False, wrap_setarch=wrap_setarch, display=disp,
                timeout=gold_timeout, pre_timeout=gold_timeout, hard_deadline=hard_deadline,
                seed_files=seed_files or None,
                x11_token=x11_token, gdsuite_sentinel=gdsuite_sentinel,
            )
            if ra.timed_out or rb.timed_out or ra.rc != rb.rc or not ra.x11_delivered or not rb.x11_delivered:
                last_fail = {
                    "id": cid, "family": fam, "graded": False, "reason": "gold_unstable_rc",
                    "unstable": 1, "gold_comps": 1,
                }
                continue

            ev_err = _check_gold_evidence(case, ra, rb)
            if ev_err is not None:
                last_fail = {
                    "id": cid, "family": fam, "graded": False, "reason": f"gold_evidence_failed:{ev_err}",
                    "unstable": 1, "gold_comps": 1,
                }
                continue

            components: list[tuple[str, object]] = []
            cross_dumps: dict[str, tuple[str, str]] = {}
            pck_launch_dumps: dict[str, tuple[str, str]] = {}
            unstable = 0
            total_gold_comps = 0
            empty_vt_gate = False
            empty_pre_gate = False
            if case.get("pre_args") and ra.has_pre and rb.has_pre:
                pout_a, perr_a = mask_import_terminal(ra.pre_stdout, ra.pre_stderr, str(gold_work), str(gold_bin), str(gold_home))
                pout_b, perr_b = mask_import_terminal(rb.pre_stdout, rb.pre_stderr, str(gold_work), str(gold_bin), str(gold_home))
                if not (
                    compare_text(pout_a, pout_b, rel_tol=rel_tol, abs_tol=abs_tol)
                    and compare_text(perr_a, perr_b, rel_tol=rel_tol, abs_tol=abs_tol)
                ):
                    total_gold_comps += 1
                    unstable += 1
                elif pout_a or perr_a or pout_b or perr_b:
                    total_gold_comps += 1
                    components.append(("pre_terminal", ((pout_a, perr_a), (pout_b, perr_b))))
                else:
                    empty_pre_gate = True
            if not case["mode"].startswith("movie_") and case["mode"] != "editor_gui":
                total_gold_comps += 1
                out_a = mask_terminal(ra.stdout, str(gold_work), str(gold_bin), str(gold_home))
                out_b = mask_terminal(rb.stdout, str(gold_work), str(gold_bin), str(gold_home))
                err_a = mask_terminal(ra.stderr, str(gold_work), str(gold_bin), str(gold_home))
                err_b = mask_terminal(rb.stderr, str(gold_work), str(gold_bin), str(gold_home))
                if compare_text(out_a, out_b, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                    err_a, err_b, rel_tol=rel_tol, abs_tol=abs_tol
                ):
                    components.append(("terminal", ((out_a, err_a), (out_b, err_b))))
                else:
                    unstable += 1
            else:
                vout_a, verr_a = mask_visual_terminal(ra.stdout, ra.stderr, str(gold_work), str(gold_bin), str(gold_home))
                vout_b, verr_b = mask_visual_terminal(rb.stdout, rb.stderr, str(gold_work), str(gold_bin), str(gold_home))
                if not (
                    compare_text(vout_a, vout_b, rel_tol=rel_tol, abs_tol=abs_tol)
                    and compare_text(verr_a, verr_b, rel_tol=rel_tol, abs_tol=abs_tol)
                ):
                    total_gold_comps += 1
                    unstable += 1
                elif vout_a or verr_a or vout_b or verr_b:
                    total_gold_comps += 1
                    components.append(("visual_terminal", ((vout_a, verr_a), (vout_b, verr_b))))
                else:
                    # Gold produced no deterministic terminal content: gate artifact credit on silence/no-errors without awarding no-op credit
                    empty_vt_gate = True

            all_rels = sorted(set(ra.files.keys()) | set(rb.files.keys()))
            grade_av = bool(case.get("grade_av", False))
            if case["mode"].startswith("movie_") and not grade_av:
                sec_ext = ".png" if fam == "audio_dsp" else ".wav"
                ra_sec = sorted(k for k in ra.files if not k.startswith(("user://", "deleted://", "import_product://", "dangling_import://", "unreferenced_import://", "pre_import::")) and k.lower().endswith(sec_ext))
                rb_sec = sorted(k for k in rb.files if not k.startswith(("user://", "deleted://", "import_product://", "dangling_import://", "unreferenced_import://", "pre_import::")) and k.lower().endswith(sec_ext))
                if ra_sec or rb_sec:
                    total_gold_comps += 1
                    if ra_sec == rb_sec and all(
                        compare_file(ra.files[k], rb.files[k], str(gold_work), str(gold_work), rel_tol=rel_tol, abs_tol=abs_tol)
                        for k in ra_sec
                    ):
                        components.append(("secondary_stream", (sec_ext, [(k, ra.files[k], rb.files[k]) for k in ra_sec])))
                    else:
                        unstable += 1
                    sec_set = set(ra_sec) | set(rb_sec)
                    all_rels = [k for k in all_rels if k not in sec_set]
            xml_tree_prefix = str(case.get("collect_xml_tree", "")).strip("/")
            if xml_tree_prefix:
                xp = xml_tree_prefix + "/"
                ra_xmls = sorted(k for k in ra.files if k.startswith(xp) and k.lower().endswith(".xml"))
                rb_xmls = sorted(k for k in rb.files if k.startswith(xp) and k.lower().endswith(".xml"))
                total_gold_comps += 1
                if ra_xmls and ra_xmls == rb_xmls:
                    components.append(("xml_manifest", ra_xmls))
                    buckets: list[list[tuple[str, Path, Path]]] = [[] for _ in range(8)]
                    for xi, xrel in enumerate(ra_xmls):
                        buckets[xi % 8].append((xrel, ra.files[xrel], rb.files[xrel]))
                    for bi, items in enumerate(buckets):
                        if not items:
                            continue
                        total_gold_comps += 1
                        if all(_xml_fast_equal(pa_x, pb_x) for _, pa_x, pb_x in items):
                            components.append(("xml_bucket", (bi, items)))
                        else:
                            unstable += 1
                else:
                    unstable += 1
                all_rels = [k for k in all_rels if not (k.startswith(xp) and k.lower().endswith(".xml"))]
            custom_cross = case.get("cross_verify_script")
            verify_pck_launch = bool(case.get("verify_pack_launch", False))
            verify_comp_user = bool(case.get("verify_compressed_user", False))
            verify_exec_mode = bool(case.get("verify_exec_mode", False))
            gltf_companions_gold = _all_gltf_companions(ra.files) | _all_gltf_companions(rb.files)
            for rel in all_rels:
                if rel in gltf_companions_gold:
                    # Companion URI referenced by a .gltf is semantically validated when stock Godot loads the .gltf
                    continue
                total_gold_comps += 1
                pa = ra.files.get(rel)
                pb = rb.files.get(rel)
                if pa is None or pb is None:
                    unstable += 1
                    continue
                logical_rel = rel.removeprefix("pre_import::")
                if logical_rel.startswith(("dangling_import://", "unreferenced_import://")):
                    unstable += 1
                    continue
                if logical_rel.startswith("deleted://"):
                    components.append(("file", (rel, pa, pb)))
                    continue
                if logical_rel.startswith("import_product://") and _is_elf(gold_bin):
                    if hard_deadline is not None and time.monotonic() >= hard_deadline:
                        return {
                            "id": cid, "family": fam, "graded": False,
                            "reason": "overall_deadline_exceeded", "unstable": 1, "gold_comps": 1,
                        }
                    s_lim = (
                        min(45.0, max(1.0, hard_deadline - time.monotonic()))
                        if hard_deadline is not None
                        else 45.0
                    )
                    imp_root_a = (gold_a_dir / "_pre_import" / "proj") if rel.startswith("pre_import::") else (gold_a_dir / "proj")
                    imp_root_b = (gold_b_dir / "_pre_import" / "proj") if rel.startswith("pre_import::") else (gold_b_dir / "proj")
                    da = _stock_semantic_dump(
                        gold_bin, pa, custom_script=custom_cross, import_root=imp_root_a, timeout=s_lim
                    )
                    db = _stock_semantic_dump(
                        gold_bin, pb, custom_script=custom_cross, import_root=imp_root_b, timeout=s_lim
                    )
                    if da is not None and db is not None and compare_text(da, db, rel_tol=rel_tol, abs_tol=abs_tol):
                        cross_dumps[rel] = (da, db)
                        components.append(("file", (rel, pa, pb)))
                    else:
                        unstable += 1
                    continue
                cm = _COMP_BIN_RE.match(rel) if verify_comp_user else None
                if cm and _is_elf(gold_bin):
                    mode_int = int(cm.group(1))
                    da = _stock_verify_compressed_user(gold_bin, pa, mode_int)
                    db = _stock_verify_compressed_user(gold_bin, pb, mode_int)
                    if da is not None and db is not None and compare_text(da, db, exact=True):
                        cross_dumps[rel] = (da, db)
                        components.append(("file", (rel, pa, pb)))
                    else:
                        unstable += 1
                    continue
                if verify_comp_user and (rel == "user://enc.bin" or rel.endswith("/enc.bin")) and _is_elf(gold_bin):
                    enc_pw = str(case.get("encrypted_user_pass", "secret_pass_48"))
                    da = _stock_verify_encrypted_user(gold_bin, pa, enc_pw)
                    db = _stock_verify_encrypted_user(gold_bin, pb, enc_pw)
                    if da is not None and db is not None and compare_text(da, db, exact=True):
                        cross_dumps[rel] = (da, db)
                        components.append(("file", (rel, pa, pb)))
                    else:
                        unstable += 1
                    continue
                suf = Path(rel.removeprefix("user://")).suffix.lower()
                if suf in _CROSS_BINARY_EXTS and _is_elf(gold_bin):
                    comps_a = [p for k, p in ra.files.items() if not k.startswith(("user://", "deleted://", "import_product://", "pre_import::"))] if suf == ".gltf" else None
                    comps_b = [p for k, p in rb.files.items() if not k.startswith(("user://", "deleted://", "import_product://", "pre_import::"))] if suf == ".gltf" else None
                    extra_csv = {k: v for k, v in case.get("files", {}).items() if k.lower().endswith(".csv") and isinstance(v, str)} if suf == ".translation" else None
                    da = _stock_semantic_dump(gold_bin, pa, custom_script=custom_cross, companions=comps_a, companion_root=gold_a_dir / "proj", extra_text_files=extra_csv)
                    db = _stock_semantic_dump(gold_bin, pb, custom_script=custom_cross, companions=comps_b, companion_root=gold_b_dir / "proj", extra_text_files=extra_csv)
                    if da is not None and db is not None and compare_text(da, db, rel_tol=rel_tol, abs_tol=abs_tol):
                        cross_dumps[rel] = (da, db)
                        components.append(("file", (rel, pa, pb)))
                    else:
                        unstable += 1
                elif compare_file(
                    pa, pb, str(gold_work), str(gold_work), rel_tol=rel_tol, abs_tol=abs_tol
                ):
                    if verify_exec_mode and _is_user_exec(pa) != _is_user_exec(pb):
                        unstable += 1
                        continue
                    if suf == ".pck" and verify_pck_launch and _is_elf(gold_bin):
                        la = _stock_launch_pack(gold_bin, pa)
                        lb = _stock_launch_pack(gold_bin, pb)
                        if la is None or lb is None or not compare_text(la, lb, rel_tol=rel_tol, abs_tol=abs_tol):
                            unstable += 1
                            continue
                        pck_launch_dumps[rel] = (la, lb)
                    components.append(("file", (rel, pa, pb)))
                elif (
                    case.get("expect_rc") == "nonzero"
                    and suf == ".pck"
                    and pa.read_bytes() == pb.read_bytes()
                    and pa.read_bytes().startswith(b"GDPC")
                ):
                    components.append(("partial_pck_stub", (rel, pa, pb)))
                else:
                    unstable += 1

            if unstable == 0 and components:
                return GoldSpec(
                    idx=idx,
                    case=case,
                    rc=ra.rc,
                    work_dir=str(gold_work),
                    components=components,
                    unstable=0,
                    gold_comps=total_gold_comps,
                    elapsed_max=max(ra.elapsed, rb.elapsed),
                    a_dir=gold_a_dir,
                    b_dir=gold_b_dir,
                    pre_elapsed_max=max(ra.pre_elapsed, rb.pre_elapsed),
                    main_elapsed_max=max(ra.main_elapsed, rb.main_elapsed),
                    gold_bin=gold_bin,
                    home_dir=str(gold_home),
                    cross_dumps=cross_dumps,
                    pck_launch_dumps=pck_launch_dumps,
                    seed_files=seed_files,
                    x11_token=x11_token,
                    gdsuite_sentinel=gdsuite_sentinel,
                    empty_visual_terminal_gate=empty_vt_gate,
                    empty_pre_terminal_gate=empty_pre_gate,
                )
            last_fail = {
                "id": cid, "family": fam, "graded": False,
                "reason": "gold_unstable_components" if components else "no_stable_components",
                "unstable": max(1, unstable), "gold_comps": max(1, total_gold_comps),
                "rc_ab": (ra.rc, rb.rc),
                "stderr_a": ra.stderr[-240:],
                "stderr_b": rb.stderr[-240:],
            }

        shutil.rmtree(gold_a_dir, ignore_errors=True)
        shutil.rmtree(gold_b_dir, ignore_errors=True)
        shutil.rmtree(seed_dir, ignore_errors=True)
        assert last_fail is not None
        return last_fail
    finally:
        _stop_xvfb(xvfb, disp_num)
        shutil.rmtree(gold_work, ignore_errors=True)
        shutil.rmtree(gold_home, ignore_errors=True)


def _grade_sub_case(
    spec: GoldSpec,
    sub_bin: Path,
    data: Path,
    run_root: Path,
    slot_idx: int,
    slot_uid: int,
    use_netns: bool,
    wrap_setarch: list[str],
    t_end: float,
) -> dict:
    case = spec.case
    cid = case["id"]
    fam = case["family"]
    rel_tol = float(case.get("rel_tol", 1e-5))
    abs_tol = float(case.get("abs_tol", 1e-9))
    needs_x = case["mode"] in ("movie_gl", "movie_vk", "editor_gui", "game_x11")
    disp_num = 140 + slot_idx
    disp = f":{disp_num}" if needs_x else None
    xvfb = _start_xvfb(disp_num) if needs_x else None

    sub_work = SUB_WORK_ROOT / f"slot_{slot_idx}"
    sub_home = SUB_HOME_ROOT / f"slot_{slot_idx}"
    sub_dir = run_root / f"c_{spec.idx}_s"
    try:
        # Enforce t_end on in-flight invocations while never unfairly charging a candidate for a clamped deadline.
        sub_pre_timeout = min(1800.0, max(10.0, 10.0 * spec.pre_elapsed_max)) if case.get("pre_args") else None
        main_ref = spec.main_elapsed_max if spec.main_elapsed_max > 0.0 else spec.elapsed_max
        sub_timeout = min(1800.0, max(10.0, 10.0 * main_ref))
        rem_start = t_end - time.monotonic()
        if rem_start <= 0.0:
            return {
                "id": cid, "family": fam, "graded": False,
                "unmeasured": True, "unstable": spec.unstable, "gold_comps": spec.gold_comps, "deadline": True,
            }
        rs = _run_one(
            sub_bin, case, data, sub_work, sub_home, sub_dir,
            uid=slot_uid, use_netns=use_netns, wrap_setarch=wrap_setarch, display=disp,
            timeout=sub_timeout, pre_timeout=sub_pre_timeout, hard_deadline=t_end,
            seed_files=spec.seed_files or None,
            x11_token=spec.x11_token,
            gdsuite_sentinel=spec.gdsuite_sentinel,
            allow_exec_fail=True,
        )
        if rs.deadline_clamped:
            return {
                "id": cid, "family": fam, "graded": False,
                "unmeasured": True, "unstable": spec.unstable, "gold_comps": spec.gold_comps, "deadline": True,
            }

        xml_tree_prefix = str(case.get("collect_xml_tree", "")).strip("/")
        xp = (xml_tree_prefix + "/") if xml_tree_prefix else ""
        expected_files = {ref[0] for kind, ref in spec.components if kind in ("file", "partial_pck_stub")}
        for kind, ref in spec.components:
            if kind == "secondary_stream":
                _, sec_items = ref
                expected_files |= {xrel for xrel, _, _ in sec_items}
        verify_comp_user = bool(case.get("verify_compressed_user", False))
        verify_exec_mode = bool(case.get("verify_exec_mode", False))
        has_terminal_comp = any(kind in ("terminal", "visual_terminal") for kind, _ in spec.components)
        req_stdout_ok = has_terminal_comp or all(tok in rs.stdout for tok in case.get("require_stdout", []))
        vt_gate_ok = True
        if spec.empty_visual_terminal_gate:
            vout_g, verr_g = mask_visual_terminal(rs.stdout, rs.stderr, str(sub_work), str(sub_bin), str(sub_home))
            vt_gate_ok = (vout_g == "" and verr_g == "")
        pre_gate_ok = True
        if spec.empty_pre_terminal_gate:
            pout_g, perr_g = mask_import_terminal(rs.pre_stdout, rs.pre_stderr, str(sub_work), str(sub_bin), str(sub_home))
            pre_gate_ok = rs.has_pre and (pout_g == "" and perr_g == "")
        if rs.timed_out or rs.rc != spec.rc or not rs.x11_delivered or not req_stdout_ok or not vt_gate_ok or not pre_gate_ok:
            extra_files: list[str] = []
            total_comps = len(spec.components)
            score = 0.0
            passed = 0
        else:
            gltf_companions_sub = _all_gltf_companions(rs.files)
            sub_file_keys = {
                k
                for k in rs.files
                if k not in gltf_companions_sub and not (xp and k.startswith(xp) and k.lower().endswith(".xml"))
            }
            extra_files = sorted(sub_file_keys - expected_files)
            total_comps = len(spec.components) + len(extra_files)
            passed = 0
            primary_media_ext = ".wav" if fam == "audio_dsp" else ".png"
            primary_file_passed = 0
            deferred_secondary: list[object] = []
            custom_cross = case.get("cross_verify_script")
            for kind, ref in spec.components:
                if kind == "xml_manifest":
                    sub_xmls = sorted(k for k in rs.files if k.startswith(xp) and k.lower().endswith(".xml"))
                    if sub_xmls == ref:
                        passed += 1
                    continue
                if kind == "xml_bucket":
                    _, items = ref
                    if all(
                        (xrel in rs.files)
                        and (_xml_fast_equal(pa_x, rs.files[xrel]) or _xml_fast_equal(pb_x, rs.files[xrel]))
                        for xrel, pa_x, pb_x in items
                    ):
                        passed += 1
                    continue
                if kind == "secondary_stream":
                    # Gate secondary-stream credit on matching at least one substantive primary artifact (AUD-01)
                    deferred_secondary.append(ref)
                    continue
                if kind == "pre_terminal":
                    (pout_a, perr_a), (pout_b, perr_b) = ref
                    pout_s, perr_s = mask_import_terminal(rs.pre_stdout, rs.pre_stderr, str(sub_work), str(sub_bin), str(sub_home))
                    pmatch_a = rs.has_pre and compare_text(pout_a, pout_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        perr_a, perr_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    pmatch_b = rs.has_pre and compare_text(pout_b, pout_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        perr_b, perr_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    if pmatch_a or pmatch_b:
                        passed += 1
                    continue
                if kind == "visual_terminal":
                    (vout_a, verr_a), (vout_b, verr_b) = ref
                    vout_s, verr_s = mask_visual_terminal(rs.stdout, rs.stderr, str(sub_work), str(sub_bin), str(sub_home))
                    vmatch_a = compare_text(vout_a, vout_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        verr_a, verr_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    vmatch_b = compare_text(vout_b, vout_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        verr_b, verr_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    if vmatch_a or vmatch_b:
                        passed += 1
                    continue
                if kind == "partial_pck_stub":
                    rel, pa, pb = ref
                    ps = rs.files.get(rel)
                    if ps is None:
                        # Clean-room failure cleanly omitted writing a partial output archive
                        passed += 1
                    else:
                        try:
                            sbytes = ps.read_bytes()
                            if sbytes == pa.read_bytes() or sbytes == pb.read_bytes():
                                passed += 1
                        except OSError:
                            pass
                    continue
                if kind == "terminal":
                    (out_a, err_a), (out_b, err_b) = ref
                    out_s = mask_terminal(rs.stdout, str(sub_work), str(sub_bin), str(sub_home))
                    err_s = mask_terminal(rs.stderr, str(sub_work), str(sub_bin), str(sub_home))
                    match_a = compare_text(out_a, out_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        err_a, err_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    match_b = compare_text(out_b, out_s, rel_tol=rel_tol, abs_tol=abs_tol) and compare_text(
                        err_b, err_s, rel_tol=rel_tol, abs_tol=abs_tol
                    )
                    if match_a or match_b:
                        passed += 1
                else:
                    rel, pa, pb = ref
                    ps = rs.files.get(rel)
                    if ps is None:
                        continue
                    if rel.startswith("deleted://"):
                        passed += 1
                        continue
                    if rel in spec.cross_dumps and spec.gold_bin is not None:
                        if time.monotonic() >= t_end:
                            return {
                                "id": cid, "family": fam, "graded": False,
                                "unmeasured": True, "unstable": spec.unstable, "gold_comps": spec.gold_comps, "deadline": True,
                            }
                        s_lim_sub = min(45.0, max(1.0, t_end - time.monotonic()))
                        cm = _COMP_BIN_RE.match(rel) if verify_comp_user else None
                        if cm:
                            ds = _stock_verify_compressed_user(spec.gold_bin, ps, int(cm.group(1)), timeout=s_lim_sub)
                        elif verify_comp_user and (rel == "user://enc.bin" or rel.endswith("/enc.bin")):
                            enc_pw = str(case.get("encrypted_user_pass", "secret_pass_48"))
                            ds = _stock_verify_encrypted_user(spec.gold_bin, ps, enc_pw, timeout=s_lim_sub)
                        else:
                            if rel.removeprefix("pre_import::").startswith("import_product://"):
                                imp_root_s = (sub_dir / "_pre_import" / "proj") if rel.startswith("pre_import::") else (sub_dir / "proj")
                                ds = _stock_semantic_dump(
                                    spec.gold_bin, ps, custom_script=custom_cross, import_root=imp_root_s, timeout=s_lim_sub
                                )
                            else:
                                suf = Path(rel.removeprefix("user://")).suffix.lower()
                                comps_s = [p for k, p in rs.files.items() if not k.startswith(("user://", "deleted://", "import_product://", "pre_import::"))] if suf == ".gltf" else None
                                extra_csv = {k: v for k, v in case.get("files", {}).items() if k.lower().endswith(".csv") and isinstance(v, str)} if suf == ".translation" else None
                                ds = _stock_semantic_dump(spec.gold_bin, ps, custom_script=custom_cross, companions=comps_s, companion_root=sub_dir / "proj", extra_text_files=extra_csv, timeout=s_lim_sub)
                        da, db = spec.cross_dumps[rel]
                        if ds is not None and (
                            compare_text(da, ds, rel_tol=rel_tol, abs_tol=abs_tol)
                            or compare_text(db, ds, rel_tol=rel_tol, abs_tol=abs_tol)
                        ):
                            passed += 1
                    elif (
                        compare_file(pa, ps, spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                        or compare_file(pb, ps, spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                        or _tres_stock_equivalent(spec.gold_bin, pa, pb, ps, rel_tol=rel_tol, abs_tol=abs_tol)
                    ):
                        if verify_exec_mode and _is_user_exec(ps) != _is_user_exec(pa):
                            continue
                        if rel in spec.pck_launch_dumps and spec.gold_bin is not None:
                            ls = _stock_launch_pack(spec.gold_bin, ps)
                            la, lb = spec.pck_launch_dumps[rel]
                            if ls is not None and (
                                compare_text(la, ls, rel_tol=rel_tol, abs_tol=abs_tol)
                                or compare_text(lb, ls, rel_tol=rel_tol, abs_tol=abs_tol)
                            ):
                                passed += 1
                        elif rel.lower().endswith(".zip") and spec.gold_bin is not None and _is_elf(spec.gold_bin):
                            za = _stock_verify_zip(spec.gold_bin, pa)
                            zs = _stock_verify_zip(spec.gold_bin, ps)
                            if za is not None and zs is not None:
                                # project.binary ECFG canonical equivalence was already verified by compare_zip;
                                # mask only its raw entry digest when comparing stock ZIPReader manifests.
                                _pb_re = re.compile(r"^(ZIP_ENTRY:project\.binary:\d+:)[0-9a-f]+$", re.MULTILINE)
                                za_n = _pb_re.sub(r"\1ECFG_CANON", za)
                                zs_n = _pb_re.sub(r"\1ECFG_CANON", zs)
                                if compare_text(za_n, zs_n, exact=True):
                                    passed += 1
                        else:
                            passed += 1
                            if (
                                not rel.startswith(("user://", "deleted://", "import_product://", "dangling_import://", "unreferenced_import://", "pre_import::"))
                                and rel.lower().endswith(primary_media_ext)
                            ):
                                primary_file_passed += 1
            for sec_ref in deferred_secondary:
                if primary_file_passed < 1:
                    continue
                sec_ext, sec_items = sec_ref
                sub_sec = sorted(
                    k for k in rs.files
                    if not k.startswith(("user://", "deleted://", "import_product://", "dangling_import://", "unreferenced_import://", "pre_import::"))
                    and k.lower().endswith(sec_ext)
                )
                exp_sec = [xrel for xrel, _, _ in sec_items]
                if sub_sec == exp_sec and all(
                    compare_file(pa_s, rs.files[xrel], spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                    or compare_file(pb_s, rs.files[xrel], spec.work_dir, str(sub_work), rel_tol=rel_tol, abs_tol=abs_tol)
                    for xrel, pa_s, pb_s in sec_items
                ):
                    passed += 1
            score = passed / total_comps

        return {
            "id": cid,
            "family": fam,
            "graded": True,
            "score": score,
            "passed": passed,
            "total": total_comps,
            "extra_files": extra_files,
            "unstable": spec.unstable,
            "gold_comps": spec.gold_comps,
            "rc_gold": spec.rc,
            "rc_sub": rs.rc,
            "sub_timeout": rs.timed_out,
        }
    finally:
        if slot_uid is not None:
            kill_user(slot_uid)
        _stop_xvfb(xvfb, disp_num)
        for d in (sub_work, sub_home, sub_dir, spec.a_dir, spec.b_dir, run_root / f"c_{spec.idx}_seed"):
            shutil.rmtree(d, ignore_errors=True)


def run_all_cases(
    *,
    gold_bin: Path,
    sub_bin: Path,
    data: Path,
    run_root: Path,
    uid: int,
    workers: int,
    deadline_s: float,
    overall_deadline: float | None = None,
) -> dict:
    """Grade every case in data/cases/cases.json with strict two-phase gold/submission isolation."""
    manifest = data / "cases/cases.json"
    if not manifest.is_file():
        raise EvaluationError(f"missing case manifest: {manifest}")
    cases = json.loads(manifest.read_text())["cases"]
    if not cases:
        raise EvaluationError("case manifest is empty")
    excl_path = data / "excluded.json"
    excluded = set(json.loads(excl_path.read_text()).get("cases", [])) if excl_path.is_file() else set()

    sub_uids = _available_sub_uids(uid)
    for u in sub_uids:
        kill_user(u)
    reset_shared_paths(run_root, uid)
    use_netns = all(netns_works(u) for u in sub_uids)
    wrap_setarch = setarch_prefix()

    results: list[dict] = []
    specs: list[GoldSpec] = []

    # Phase 1: Run all gold A/B pairs inside root-only 0700 /run/verifier before any submission code runs.
    gold_workers = max(1, min(workers, 6))
    gold_slots: queue.Queue[int] = queue.Queue()
    for s in range(gold_workers):
        gold_slots.put(s)

    def _gold_task(idx: int, c: dict) -> GoldSpec | dict:
        if overall_deadline is not None and time.monotonic() >= overall_deadline:
            return {"id": c["id"], "family": c["family"], "graded": False, "reason": "overall_deadline_exceeded"}
        s = gold_slots.get()
        try:
            return _run_gold_case(idx, c, gold_bin, data, run_root, wrap_setarch, s, hard_deadline=overall_deadline)
        finally:
            gold_slots.put(s)

    gold_pool = concurrent.futures.ThreadPoolExecutor(max_workers=gold_workers)
    try:
        gold_fut_to_case: dict[concurrent.futures.Future, dict] = {}
        for idx, c in enumerate(cases):
            if c["id"] in excluded:
                results.append({"id": c["id"], "family": c["family"], "graded": False, "reason": "excluded"})
                continue
            gold_fut_to_case[gold_pool.submit(_gold_task, idx, c)] = c
        pending_g = set(gold_fut_to_case.keys())
        while pending_g:
            wait_t = (
                max(0.05, overall_deadline - time.monotonic())
                if overall_deadline is not None
                else None
            )
            done_g, pending_g = concurrent.futures.wait(
                pending_g, timeout=wait_t, return_when=concurrent.futures.FIRST_COMPLETED
            )
            for fut in done_g:
                res = fut.result()
                if isinstance(res, GoldSpec):
                    specs.append(res)
                else:
                    results.append(res)
            if overall_deadline is not None and time.monotonic() >= overall_deadline and pending_g:
                for pf in pending_g:
                    pf.cancel()
                    pc = gold_fut_to_case[pf]
                    results.append({"id": pc["id"], "family": pc["family"], "graded": False, "reason": "overall_deadline_exceeded"})
                break
    finally:
        gold_pool.shutdown(wait=False, cancel_futures=True)

    specs.sort(key=lambda sp: sp.idx)

    # Zero silent gold-case dropping: any ungradable/unstable required case invalidates the run.
    ungradable = [
        (r["id"], r.get("reason"), r.get("rc_ab"), r.get("stderr_a", ""), r.get("stderr_b", ""))
        for r in results
        if r.get("reason") not in (None, "excluded")
    ]
    if ungradable:
        for sp in specs:
            shutil.rmtree(sp.a_dir, ignore_errors=True)
            shutil.rmtree(sp.b_dir, ignore_errors=True)
        raise EvaluationError(
            f"gold reference ungradable/unstable on {len(ungradable)} case(s): {ungradable[:5]}"
        )

    # Phase 2: Start submission budget AFTER Phase 1, bounded by overall verifier deadline reserve.
    t_end = time.monotonic() + deadline_s
    if overall_deadline is not None:
        t_end = min(t_end, overall_deadline)
    sub_workers = max(1, min(workers, len(sub_uids)))
    sub_slots: queue.Queue[tuple[int, int]] = queue.Queue()
    for s in range(sub_workers):
        sub_slots.put((s, sub_uids[s]))

    def _sub_task(spec: GoldSpec) -> dict:
        if time.monotonic() >= t_end:
            for d in (spec.a_dir, spec.b_dir):
                shutil.rmtree(d, ignore_errors=True)
            return {
                "id": spec.case["id"], "family": spec.case["family"], "graded": False,
                "unmeasured": True, "unstable": spec.unstable, "gold_comps": spec.gold_comps, "deadline": True,
            }
        slot_idx, slot_uid = sub_slots.get()
        try:
            return _grade_sub_case(spec, sub_bin, data, run_root, slot_idx, slot_uid, use_netns, wrap_setarch, t_end)
        finally:
            sub_slots.put((slot_idx, slot_uid))

    sub_pool = concurrent.futures.ThreadPoolExecutor(max_workers=sub_workers)
    try:
        fut_to_spec = {sub_pool.submit(_sub_task, sp): sp for sp in specs}
        pending_s = set(fut_to_spec.keys())
        while pending_s:
            rem_s = t_end - time.monotonic()
            if rem_s <= 0.0:
                for u in sub_uids:
                    kill_user(u)
                for pf in pending_s:
                    pf.cancel()
                    sp = fut_to_spec[pf]
                    for d in (sp.a_dir, sp.b_dir):
                        shutil.rmtree(d, ignore_errors=True)
                    results.append(
                        {
                            "id": sp.case["id"], "family": sp.case["family"], "graded": False,
                            "unmeasured": True, "unstable": sp.unstable, "gold_comps": sp.gold_comps, "deadline": True,
                        }
                    )
                break
            done_s, pending_s = concurrent.futures.wait(
                pending_s, timeout=max(0.05, rem_s), return_when=concurrent.futures.FIRST_COMPLETED
            )
            for fut in done_s:
                sp = fut_to_spec[fut]
                if fut.cancelled():
                    for d in (sp.a_dir, sp.b_dir):
                        shutil.rmtree(d, ignore_errors=True)
                    results.append(
                        {
                            "id": sp.case["id"], "family": sp.case["family"], "graded": False,
                            "unmeasured": True, "unstable": sp.unstable, "gold_comps": sp.gold_comps, "deadline": True,
                        }
                    )
                else:
                    results.append(fut.result())
    finally:
        for u in sub_uids:
            kill_user(u)
        sub_pool.shutdown(wait=False, cancel_futures=True)

    for u in sub_uids:
        kill_user(u)
    unmeasured = [r["id"] for r in results if r.get("unmeasured")]
    if unmeasured:
        raise EvaluationError(
            f"deterministic grading phase budget ({deadline_s:.0f}s) expired before measuring {len(unmeasured)} case(s)"
        )
    total_gold_comps = sum(r.get("gold_comps", 0) for r in results)
    total_unstable = sum(r.get("unstable", 0) for r in results)
    if total_unstable > 0:
        raise EvaluationError(f"gold instability detected: {total_unstable}/{total_gold_comps} components")

    by_fam: dict[str, list[float]] = {}
    all_fams = sorted({c["family"] for c in cases})
    for r in results:
        if r.get("graded"):
            by_fam.setdefault(r["family"], []).append(float(r["score"]))

    family_shares: dict[str, float] = {}
    for fam in all_fams:
        scores = by_fam.get(fam, [])
        if not scores:
            raise EvaluationError(f"family {fam!r} has zero gradable cases")
        family_shares[fam] = sum(scores) / len(scores)

    det = sum(family_shares.values()) / len(family_shares)
    return {
        "deterministic": det,
        "families": family_shares,
        "graded_cases": sum(1 for r in results if r.get("graded")),
        "total_cases": len(cases),
        "unstable_components": total_unstable,
        "gold_components": total_gold_comps,
        "setarch": bool(wrap_setarch),
        "cases": results,
    }
