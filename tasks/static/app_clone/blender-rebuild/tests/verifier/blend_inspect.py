#!/usr/bin/env python3
"""Canonical structural digest of a .blend file, executed inside gold Blender with --disable-autoexec.

Usage:
  /opt/gold/blender -b --factory-startup -Y --threads 1 --python-exit-code 1 \
      --python blend_inspect.py -- <input.blend> <output.json>
"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import bpy
import numpy as np


def rfloat(v: float, ndigits: int = 5) -> float:
    return round(float(v), ndigits)


def vec(seq) -> list[float]:
    return [rfloat(x) for x in seq]


def _id_key(id_block) -> str:
    """Return a library-qualified datablock key so linked and local same-name IDs never collide."""
    lib = getattr(id_block, "library", None)
    if lib is not None and getattr(lib, "filepath", None):
        return f"{id_block.name}@{os.path.basename(lib.filepath)}"
    return id_block.name


def _canonical_seam_edges(me) -> list[list[list[float]]]:
    """Return sorted canonical undirected endpoint coordinates for every UV-seam edge on `me`."""
    verts = [(rfloat(v.co.x, 4), rfloat(v.co.y, 4), rfloat(v.co.z, 4)) for v in getattr(me, "vertices", ())]
    if not verts:
        return []
    n_v = len(verts)
    seams: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
    for edge in getattr(me, "edges", ()):
        if not getattr(edge, "use_seam", False):
            continue
        ev = getattr(edge, "vertices", ())
        if len(ev) != 2:
            continue
        i0, i1 = int(ev[0]), int(ev[1])
        if 0 <= i0 < n_v and 0 <= i1 < n_v:
            p0, p1 = verts[i0], verts[i1]
            seams.append((p0, p1) if p0 <= p1 else (p1, p0))
    seams.sort()
    return [[list(a), list(b)] for a, b in seams]


def _canonical_sharp_edges(me) -> list[list[list[float]]]:
    """Return sorted canonical undirected endpoint coordinates for every sharp edge on `me`."""
    verts = [(rfloat(v.co.x, 4), rfloat(v.co.y, 4), rfloat(v.co.z, 4)) for v in getattr(me, "vertices", ())]
    if not verts:
        return []
    n_v = len(verts)
    attrs = getattr(me, "attributes", None)
    sharp_attr = attrs.get("sharp_edge") if hasattr(attrs, "get") else None
    sharp_data = getattr(sharp_attr, "data", None) if sharp_attr is not None else None
    sharps: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
    for idx, edge in enumerate(getattr(me, "edges", ())):
        is_sharp = bool(getattr(edge, "use_edge_sharp", False))
        if not is_sharp and sharp_data is not None and idx < len(sharp_data):
            is_sharp = bool(getattr(sharp_data[idx], "value", False))
        if not is_sharp:
            continue
        ev = getattr(edge, "vertices", ())
        if len(ev) != 2:
            continue
        i0, i1 = int(ev[0]), int(ev[1])
        if 0 <= i0 < n_v and 0 <= i1 < n_v:
            p0, p1 = verts[i0], verts[i1]
            sharps.append((p0, p1) if p0 <= p1 else (p1, p0))
    sharps.sort()
    return [[list(a), list(b)] for a, b in sharps]


def _canonical_smooth_faces(me) -> dict[str, object]:
    """Return canonical digest of smooth-shaded polygons keyed by cyclic vertex coordinates."""
    verts = [(rfloat(v.co.x, 4), rfloat(v.co.y, 4), rfloat(v.co.z, 4)) for v in getattr(me, "vertices", ())]
    n_v = len(verts)
    attrs = getattr(me, "attributes", None)
    sharp_face_attr = attrs.get("sharp_face") if hasattr(attrs, "get") else None
    sharp_face_data = getattr(sharp_face_attr, "data", None) if sharp_face_attr is not None else None
    smooth_polys: list[list[list[float]]] = []
    for idx, poly in enumerate(getattr(me, "polygons", ())):
        if sharp_face_data is not None and idx < len(sharp_face_data):
            is_smooth = not bool(getattr(sharp_face_data[idx], "value", False))
        else:
            is_smooth = bool(getattr(poly, "use_smooth", False))
        if not is_smooth:
            continue
        pverts = list(getattr(poly, "vertices", ()))
        if not pverts or any(not (0 <= int(vi) < n_v) for vi in pverts):
            continue
        coords = [verts[int(vi)] for vi in pverts]
        min_pos = min(range(len(coords)), key=lambda i: coords[i])
        rot = coords[min_pos:] + coords[:min_pos]
        smooth_polys.append([list(c) for c in rot])
    smooth_polys.sort()
    digest = (
        hashlib.sha256(json.dumps(smooth_polys, separators=(",", ":")).encode("utf-8")).hexdigest()
        if smooth_polys
        else None
    )
    return {"count": len(smooth_polys), "sha256": digest}


def _canonical_uv_pins(me) -> dict[str, dict[str, object]]:
    """Return per-UV-layer canonical pinned face-corner digests, treating missing pin data as unpinned."""
    verts = [(rfloat(v.co.x, 4), rfloat(v.co.y, 4), rfloat(v.co.z, 4)) for v in getattr(me, "vertices", ())]
    n_v = len(verts)
    attrs = getattr(me, "attributes", None)
    polys = list(getattr(me, "polygons", ()))
    out: dict[str, dict[str, object]] = {}
    for uv_layer in sorted(getattr(me, "uv_layers", ()), key=lambda u: u.name):
        uv_data = getattr(uv_layer, "data", None)
        pin_attr = attrs.get(f".pn.{uv_layer.name}") if hasattr(attrs, "get") else None
        pin_attr_data = getattr(pin_attr, "data", None) if pin_attr is not None else None
        pin_seq = getattr(uv_layer, "pin", None)
        pinned_corners: list[list[list[float]]] = []
        for poly in polys:
            pverts = list(getattr(poly, "vertices", ()))
            ploops = list(getattr(poly, "loop_indices", ()))
            if not pverts or len(ploops) != len(pverts):
                continue
            if any(not (0 <= int(vi) < n_v) for vi in pverts):
                continue
            corners: list[list[float]] = []
            for vi, li in zip(pverts, ploops, strict=True):
                vx, vy, vz = verts[int(vi)]
                if uv_data is not None and 0 <= int(li) < len(uv_data):
                    uv_co = uv_data[int(li)].uv
                    u_val, v_val = rfloat(uv_co[0], 4), rfloat(uv_co[1], 4)
                else:
                    u_val, v_val = 0.0, 0.0
                corners.append([vx, vy, vz, u_val, v_val])
            for k, li in enumerate(ploops):
                idx = int(li)
                if pin_attr_data is not None and 0 <= idx < len(pin_attr_data):
                    is_pin = bool(pin_attr_data[idx].value)
                elif pin_seq is not None and 0 <= idx < len(pin_seq):
                    pv = pin_seq[idx]
                    is_pin = bool(getattr(pv, "value", pv))
                elif uv_data is not None and 0 <= idx < len(uv_data):
                    is_pin = bool(getattr(uv_data[idx], "pin_uv", False))
                else:
                    is_pin = False
                if is_pin:
                    pinned_corners.append(corners[k:] + corners[:k])
        pinned_corners.sort()
        digest = (
            hashlib.sha256(json.dumps(pinned_corners, separators=(",", ":")).encode("utf-8")).hexdigest()
            if pinned_corners
            else None
        )
        out[uv_layer.name] = {"count": len(pinned_corners), "sha256": digest}
    return out


def _canonical_mesh_geom(me) -> dict:
    """Order-independent canonical geometry/winding/UV/material digest catching moved vertices, flipped faces, and changed diagonals."""
    verts = [(float(v.co.x), float(v.co.y), float(v.co.z)) for v in getattr(me, "vertices", ())]
    xs = [p[0] for p in verts] or [0.0]
    ys = [p[1] for p in verts] or [0.0]
    zs = [p[2] for p in verts] or [0.0]
    v_sum = [rfloat(sum(p[0] for p in verts), 4), rfloat(sum(p[1] for p in verts), 4), rfloat(sum(p[2] for p in verts), 4)]
    v_l2 = [
        rfloat(sum(p[0] * p[0] for p in verts), 4),
        rfloat(sum(p[1] * p[1] for p in verts), 4),
        rfloat(sum(p[2] * p[2] for p in verts), 4),
        rfloat(sum(p[0] * p[1] for p in verts), 4),
        rfloat(sum(p[1] * p[2] for p in verts), 4),
        rfloat(sum(p[2] * p[0] for p in verts), 4),
    ]
    uv_layers = getattr(me, "uv_layers", ())
    active_uv = getattr(uv_layers, "active", None)
    if active_uv is None and len(uv_layers) > 0:
        active_uv = uv_layers[0]
    uv_data = getattr(active_uv, "data", None) if active_uv is not None else None

    if hasattr(me, "calc_loop_triangles"):
        me.calc_loop_triangles()
    loop_tris = getattr(me, "loop_triangles", ())
    tris: list[tuple] = []
    signed_vol = 0.0
    nx_sum = ny_sum = nz_sum = 0.0
    edge_len_sum = 0.0
    uv_su = uv_sv = uv_su2 = uv_sv2 = uv_suv = 0.0
    mat_counts: dict[str, int] = {}

    def _add_tri(vi: tuple[int, int, int], li: tuple[int, int, int] | None, mat_idx: int) -> None:
        nonlocal signed_vol, nx_sum, ny_sum, nz_sum, edge_len_sum, uv_su, uv_sv, uv_su2, uv_sv2, uv_suv
        p0, p1, p2 = verts[vi[0]], verts[vi[1]], verts[vi[2]]
        # Cross product & signed volume (flips sign on reversed winding)
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        cx, cy, cz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
        nx_sum += cx
        ny_sum += cy
        nz_sum += cz
        signed_vol += (p0[0] * (p1[1] * p2[2] - p1[2] * p2[1]) + p0[1] * (p1[2] * p2[0] - p1[0] * p2[2]) + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])) / 6.0
        for u, w in ((p0, p1), (p1, p2), (p2, p0)):
            dx, dy, dz = u[0] - w[0], u[1] - w[1], u[2] - w[2]
            edge_len_sum += (dx * dx + dy * dy + dz * dz) ** 0.5
        corners = []
        for idx_pos, v_i in enumerate(vi):
            px, py, pz = verts[v_i]
            if uv_data is not None and li is not None and li[idx_pos] < len(uv_data):
                uv = uv_data[li[idx_pos]].uv
                u_val, v_val = float(uv[0]), float(uv[1])
                uv_su += u_val
                uv_sv += v_val
                uv_su2 += u_val * u_val
                uv_sv2 += v_val * v_val
                uv_suv += u_val * v_val
                corners.append((rfloat(px, 3), rfloat(py, 3), rfloat(pz, 3), rfloat(u_val, 3), rfloat(v_val, 3)))
            else:
                corners.append((rfloat(px, 3), rfloat(py, 3), rfloat(pz, 3)))
        c0, c1, c2 = corners
        canon = min((c0, c1, c2), (c1, c2, c0), (c2, c0, c1))
        tris.append((int(mat_idx), canon[0], canon[1], canon[2]))
        mk = str(int(mat_idx))
        mat_counts[mk] = mat_counts.get(mk, 0) + 1

    if loop_tris:
        for lt in loop_tris:
            _add_tri(tuple(lt.vertices), tuple(lt.loops) if hasattr(lt, "loops") else None, int(getattr(lt, "material_index", 0)))
    else:
        for poly in getattr(me, "polygons", ()):
            pverts = list(getattr(poly, "vertices", ()))
            ploops = list(getattr(poly, "loop_indices", ())) if hasattr(poly, "loop_indices") else []
            mi = int(getattr(poly, "material_index", 0))
            for k in range(1, len(pverts) - 1):
                vi = (pverts[0], pverts[k], pverts[k + 1])
                li = (ploops[0], ploops[k], ploops[k + 1]) if len(ploops) == len(pverts) else None
                _add_tri(vi, li, mi)

    tris.sort()
    return {
        "verts": len(verts),
        "edges": len(getattr(me, "edges", ())),
        "polys": len(getattr(me, "polygons", ())),
        "tris": len(tris),
        "bbox": [rfloat(min(xs)), rfloat(max(xs)), rfloat(min(ys)), rfloat(max(ys)), rfloat(min(zs)), rfloat(max(zs))],
        "vert_sum": v_sum,
        "vert_l2": v_l2,
        "signed_vol": rfloat(signed_vol, 4),
        "normal_sum": [rfloat(nx_sum, 3), rfloat(ny_sum, 3), rfloat(nz_sum, 3)],
        "edge_len_sum": rfloat(edge_len_sum, 4),
        "uv_moment": [rfloat(uv_su, 3), rfloat(uv_sv, 3), rfloat(uv_su2, 3), rfloat(uv_sv2, 3), rfloat(uv_suv, 3)] if uv_data is not None else None,
        "mat_tri_counts": mat_counts,
        "all_tris": [[t[0], list(t[1]), list(t[2]), list(t[3])] for t in tris],
        "materials": [m.name if m else None for m in getattr(me, "materials", ())],
        "uv_layers": sorted(u.name for u in uv_layers),
        "seam_edges": _canonical_seam_edges(me),
        "sharp_edges": _canonical_sharp_edges(me),
        "smooth_faces": _canonical_smooth_faces(me),
        "uv_pins": _canonical_uv_pins(me),
    }


def _serialize_matrix4(mw) -> list[list[float]] | None:
    if mw is None:
        return None
    try:
        return [[rfloat(mw[r][c], 4) for c in range(4)] for r in range(4)]
    except (TypeError, IndexError):
        return None


def _layer_collection_exclusions(lc) -> dict[str, bool]:
    out: dict[str, bool] = {}
    if lc is None:
        return out
    col = getattr(lc, "collection", None)
    if col is not None:
        out[_id_key(col)] = bool(getattr(lc, "exclude", False))
    for ch in getattr(lc, "children", ()):
        out.update(_layer_collection_exclusions(ch))
    return out


def _layer_collection_flags(lc) -> dict[str, dict[str, bool]]:
    out: dict[str, dict[str, bool]] = {}
    if lc is None:
        return out
    col = getattr(lc, "collection", None)
    if col is not None:
        out[_id_key(col)] = {
            "holdout": bool(getattr(lc, "holdout", False)),
            "indirect_only": bool(getattr(lc, "indirect_only", False)),
        }
    for ch in getattr(lc, "children", ()):
        out.update(_layer_collection_flags(ch))
    return out


def _socket_default(sock):
    val = getattr(sock, "default_value", None)
    if val is None:
        return None
    if isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return rfloat(val, 4)
    if isinstance(val, str):
        return val
    try:
        seq = list(val)
        if seq and all(isinstance(x, (int, float)) for x in seq):
            return [rfloat(x, 4) for x in seq]
    except TypeError:
        pass
    return None


_NODE_PROP_KEYS = (
    "operation",
    "blend_type",
    "interpolation",
    "distribution",
    "space",
    "extension",
    "projection",
    "use_clamp",
    "invert",
    "data_type",
    "input_type",
    "vector_type",
    "distance_metric",
    "feature",
    "noise_type",
    "noise_dimensions",
    "wave_type",
    "bands_direction",
    "musgrave_type",
    "gradient_type",
    "mode",
)


def _serialize_node_tree(nt, output_type: str) -> tuple[list, list, dict, dict]:
    """Serialize all nodes, links, socket defaults (including linked fallbacks), and key node properties."""
    nodes = sorted(
        (
            n.type,
            n.name,
            bool(getattr(n, "mute", False)),
            getattr(n, "target", None) if n.type == output_type else None,
            bool(getattr(n, "is_active_output", False)) if n.type == output_type else None,
        )
        for n in nt.nodes
    )
    links = sorted(
        (
            lk.from_node.name,
            getattr(lk.from_socket, "identifier", None) or lk.from_socket.name,
            lk.to_node.name,
            getattr(lk.to_socket, "identifier", None) or lk.to_socket.name,
            bool(getattr(lk, "is_muted", False)),
        )
        for lk in getattr(nt, "links", ())
    )
    inputs: dict[str, dict[str, object]] = {}
    props: dict[str, dict[str, object]] = {}
    for n in sorted(nt.nodes, key=lambda x: x.name):
        sock_vals: dict[str, object] = {}
        for idx, sock in enumerate(getattr(n, "inputs", ())):
            dv = _socket_default(sock)
            if dv is not None:
                sid = getattr(sock, "identifier", None) or getattr(sock, "name", str(idx))
                sock_vals[f"{idx}:{sid}"] = dv
        if sock_vals:
            inputs[n.name] = sock_vals
        nprops: dict[str, object] = {}
        for pk in _NODE_PROP_KEYS:
            if hasattr(n, pk):
                pv = getattr(n, pk)
                if isinstance(pv, (bool, int, str)):
                    nprops[pk] = pv
                elif isinstance(pv, float):
                    nprops[pk] = rfloat(pv, 4)
        im = getattr(n, "image", None)
        if im is not None and getattr(im, "name", None):
            nprops["image"] = _id_key(im)
        cr = getattr(n, "color_ramp", None)
        if cr is not None and getattr(cr, "elements", None):
            nprops["color_ramp"] = [
                [rfloat(el.position, 4), [rfloat(c, 4) for c in el.color]]
                for el in cr.elements
            ]
        if nprops:
            props[n.name] = nprops
    return nodes, links, inputs, props


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    blend_path, out_path = argv[0], argv[1]
    bpy.ops.wm.open_mainfile(filepath=blend_path, load_ui=False)

    dg = bpy.context.evaluated_depsgraph_get()
    scenes = {}
    for sc in sorted(bpy.data.scenes, key=lambda s: s.name):
        wld = getattr(sc, "world", None)
        vs = getattr(sc, "view_settings", None)
        ds = getattr(sc, "display_settings", None)
        cyc = getattr(sc, "cycles", None)
        root_col = getattr(sc, "collection", None)
        scenes[sc.name] = {
            "frame_start": sc.frame_start,
            "frame_end": sc.frame_end,
            "frame_current": sc.frame_current,
            "render_engine": sc.render.engine,
            "res": [sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage],
            "pixel_aspect": [
                rfloat(getattr(sc.render, "pixel_aspect_x", 1.0), 4),
                rfloat(getattr(sc.render, "pixel_aspect_y", 1.0), 4),
            ],
            "film_transparent": bool(getattr(sc.render, "film_transparent", False)),
            "use_simplify": bool(getattr(sc.render, "use_simplify", False)),
            "render_border": {
                "use_border": bool(getattr(sc.render, "use_border", False)),
                "use_crop_to_border": bool(getattr(sc.render, "use_crop_to_border", False)),
                "min_x": rfloat(getattr(sc.render, "border_min_x", 0.0), 4),
                "max_x": rfloat(getattr(sc.render, "border_max_x", 1.0), 4),
                "min_y": rfloat(getattr(sc.render, "border_min_y", 0.0), 4),
                "max_y": rfloat(getattr(sc.render, "border_max_y", 1.0), 4),
            },
            "cycles_film_exposure": rfloat(getattr(cyc, "film_exposure", 1.0), 4),
            "cycles_cull": {
                "use_camera_cull": bool(getattr(cyc, "use_camera_cull", False)),
                "camera_cull_margin": rfloat(getattr(cyc, "camera_cull_margin", 0.1), 4),
                "use_distance_cull": bool(getattr(cyc, "use_distance_cull", False)),
                "distance_cull_margin": rfloat(getattr(cyc, "distance_cull_margin", 50.0), 4),
            },
            "cycles_clamp": {
                "direct_enabled": float(getattr(cyc, "sample_clamp_direct", 0.0)) > 0.0,
                "direct": rfloat(getattr(cyc, "sample_clamp_direct", 0.0), 6),
                "indirect_enabled": float(getattr(cyc, "sample_clamp_indirect", 0.0)) > 0.0,
                "indirect": rfloat(getattr(cyc, "sample_clamp_indirect", 0.0), 6),
            },
            "view_settings": {
                "display_device": getattr(ds, "display_device", None),
                "view_transform": getattr(vs, "view_transform", None),
                "look": getattr(vs, "look", None),
                "exposure": rfloat(getattr(vs, "exposure", 0.0), 4),
                "gamma": rfloat(getattr(vs, "gamma", 1.0), 4),
                "use_curve_mapping": bool(getattr(vs, "use_curve_mapping", False)),
            },
            "world": _id_key(wld) if wld is not None else None,
            "active_camera": _id_key(sc.camera) if getattr(sc, "camera", None) is not None else None,
            "view_layers": sorted(vl.name for vl in sc.view_layers),
            "view_layer_use": {
                vl.name: {
                    "use": bool(getattr(vl, "use", True)),
                    "use_sky": bool(getattr(vl, "use_sky", True)),
                    "use_solid": bool(getattr(vl, "use_solid", True)),
                    "use_volumes": bool(getattr(vl, "use_volumes", True)),
                }
                for vl in sorted(sc.view_layers, key=lambda v: v.name)
            },
            "view_layer_exclusions": {
                vl.name: _layer_collection_exclusions(getattr(vl, "layer_collection", None))
                for vl in sorted(sc.view_layers, key=lambda v: v.name)
            },
            "view_layer_flags": {
                vl.name: _layer_collection_flags(getattr(vl, "layer_collection", None))
                for vl in sorted(sc.view_layers, key=lambda v: v.name)
            },
            "root_objects": sorted(_id_key(o) for o in getattr(root_col, "objects", ())),
            "root_collections": sorted(_id_key(ch) for ch in getattr(root_col, "children", ())),
            "objects": sorted(_id_key(o) for o in sc.objects),
        }

    objects = {}
    for o in sorted(bpy.data.objects, key=_id_key):
        ev = o.evaluated_get(dg)
        ov = getattr(o, "override_library", None)
        lib = getattr(o, "library", None)
        mw = getattr(ev, "matrix_world", None)
        world_loc = vec(mw.translation) if (mw is not None and hasattr(mw, "translation")) else vec(o.location)
        world_mat = _serialize_matrix4(mw)
        ad = getattr(o, "animation_data", None)
        act_ref = getattr(ad, "action", None) if ad is not None else None
        entry = {
            "type": o.type,
            "location": vec(o.location),
            "action": _id_key(act_ref) if act_ref is not None else None,
            "delta_location": vec(getattr(o, "delta_location", (0.0, 0.0, 0.0))),
            "delta_rotation_euler": vec(getattr(o, "delta_rotation_euler", (0.0, 0.0, 0.0))),
            "delta_scale": vec(getattr(o, "delta_scale", (1.0, 1.0, 1.0))),
            "world_location": world_loc,
            "world_matrix": world_mat,
            "rotation_euler": vec(o.rotation_euler),
            "scale": vec(o.scale),
            "hide_viewport": bool(getattr(o, "hide_viewport", False)),
            "hide_render": bool(getattr(o, "hide_render", False)),
            "is_holdout": bool(getattr(ev, "is_holdout", getattr(o, "is_holdout", False))),
            "is_shadow_catcher": bool(getattr(ev, "is_shadow_catcher", getattr(o, "is_shadow_catcher", False))),
            "cycles_cull": {
                "use_camera_cull": bool(getattr(getattr(o, "cycles", None), "use_camera_cull", False)),
                "use_distance_cull": bool(getattr(getattr(o, "cycles", None), "use_distance_cull", False)),
            },
            "ray_visibility": {
                "camera": bool(getattr(ev, "visible_camera", getattr(o, "visible_camera", True))),
                "diffuse": bool(getattr(ev, "visible_diffuse", getattr(o, "visible_diffuse", True))),
                "glossy": bool(getattr(ev, "visible_glossy", getattr(o, "visible_glossy", True))),
                "transmission": bool(getattr(ev, "visible_transmission", getattr(o, "visible_transmission", True))),
                "volume_scatter": bool(getattr(ev, "visible_volume_scatter", getattr(o, "visible_volume_scatter", True))),
                "shadow": bool(getattr(ev, "visible_shadow", getattr(o, "visible_shadow", True))),
            },
            "modifiers": [(m.name, m.type) for m in o.modifiers],
            "constraints": [(c.name, c.type) for c in o.constraints],
            "active_material_index": int(getattr(o, "active_material_index", 0)),
            "material_slots": [
                {
                    "link": getattr(slot, "link", "DATA"),
                    "material": _id_key(slot.material) if getattr(slot, "material", None) is not None else None,
                }
                for slot in getattr(o, "material_slots", ())
            ],
            "library": os.path.basename(lib.filepath) if lib is not None else None,
            "is_missing_data": bool(getattr(o, "is_missing", False)),
            "override": (
                {
                    "reference_name": ov.reference.name if getattr(ov, "reference", None) else None,
                    "reference_library": (
                        os.path.basename(ov.reference.library.filepath)
                        if (getattr(ov, "reference", None) and getattr(ov.reference, "library", None))
                        else None
                    ),
                }
                if ov is not None
                else None
            ),
            "idprops": {
                k: (list(o[k]) if hasattr(o[k], "to_list") else o[k])
                for k in sorted(o.keys())
                if k != "_RNA_UI" and (isinstance(o[k], (int, float, str, bool)) or hasattr(o[k], "to_list"))
            },
        }
        if o.type == "MESH":
            me = ev.to_mesh()
            entry["mesh"] = _canonical_mesh_geom(me)
            ev.to_mesh_clear()
        elif o.type == "CAMERA" and getattr(o, "data", None) is not None:
            cd = o.data
            dof = getattr(cd, "dof", None)
            focus_obj = getattr(dof, "focus_object", None) if dof is not None else None
            entry["camera"] = {
                "type": getattr(cd, "type", None),
                "lens": rfloat(getattr(cd, "lens", 0.0), 3),
                "ortho_scale": rfloat(getattr(cd, "ortho_scale", 0.0), 3),
                "shift_x": rfloat(getattr(cd, "shift_x", 0.0), 4),
                "shift_y": rfloat(getattr(cd, "shift_y", 0.0), 4),
                "sensor_fit": getattr(cd, "sensor_fit", None),
                "sensor_width": rfloat(getattr(cd, "sensor_width", 0.0), 3),
                "sensor_height": rfloat(getattr(cd, "sensor_height", 0.0), 3),
                "clip_start": rfloat(getattr(cd, "clip_start", 0.0), 4),
                "clip_end": rfloat(getattr(cd, "clip_end", 0.0), 2),
                "dof": {
                    "use_dof": bool(getattr(dof, "use_dof", False)),
                    "focus_distance": rfloat(getattr(dof, "focus_distance", 10.0), 4),
                    "focus_object": _id_key(focus_obj) if focus_obj is not None else None,
                    "aperture_fstop": rfloat(getattr(dof, "aperture_fstop", 2.8), 4),
                    "aperture_blades": int(getattr(dof, "aperture_blades", 0)),
                    "aperture_ratio": rfloat(getattr(dof, "aperture_ratio", 1.0), 4),
                    "aperture_rotation": rfloat(getattr(dof, "aperture_rotation", 0.0), 4),
                },
            }
        elif o.type == "LIGHT" and getattr(o, "data", None) is not None:
            ld = o.data
            lnodes, llinks, linputs, lprops = [], [], {}, {}
            if getattr(ld, "use_nodes", False) and getattr(ld, "node_tree", None):
                lnodes, llinks, linputs, lprops = _serialize_node_tree(ld.node_tree, "OUTPUT_LIGHT")
            lcyc = getattr(ld, "cycles", None)
            entry["light"] = {
                "type": getattr(ld, "type", None),
                "energy": rfloat(getattr(ld, "energy", 0.0), 3),
                "color": vec(getattr(ld, "color", (1.0, 1.0, 1.0))),
                "shadow_soft_size": rfloat(getattr(ld, "shadow_soft_size", 0.0), 4),
                "use_shadow": bool(getattr(ld, "use_shadow", True)),
                "cycles_max_bounces": int(getattr(lcyc, "max_bounces", 1024)),
                "use_nodes": bool(getattr(ld, "use_nodes", False)),
                "nodes": lnodes,
                "links": llinks,
                "inputs": linputs,
                "props": lprops,
            }
        objects[_id_key(o)] = entry

    # Inventory ALL mesh datablocks independently of scene objects (catches dropped fake-user/orphan meshes)
    meshes = {}
    for me in sorted(bpy.data.meshes, key=_id_key):
        lib = getattr(me, "library", None)
        meshes[_id_key(me)] = {
            "use_fake_user": bool(getattr(me, "use_fake_user", False)),
            "users": int(getattr(me, "users", 0)),
            "verts": len(getattr(me, "vertices", ())),
            "edges": len(getattr(me, "edges", ())),
            "polys": len(getattr(me, "polygons", ())),
            "seam_edges": _canonical_seam_edges(me),
            "sharp_edges": _canonical_sharp_edges(me),
            "smooth_faces": _canonical_smooth_faces(me),
            "uv_pins": _canonical_uv_pins(me),
            "library": os.path.basename(lib.filepath) if lib is not None else None,
            "is_missing": bool(getattr(me, "is_missing", False)),
        }

    materials = {}
    for m in sorted(bpy.data.materials, key=_id_key):
        nodes, links, inputs, props = [], [], {}, {}
        if m.use_nodes and m.node_tree:
            nodes, links, inputs, props = _serialize_node_tree(m.node_tree, "OUTPUT_MATERIAL")
        materials[_id_key(m)] = {"use_nodes": bool(m.use_nodes), "nodes": nodes, "links": links, "inputs": inputs, "props": props}

    images = {}
    for im in sorted(bpy.data.images, key=_id_key):
        if im.name == "Render Result":
            continue
        im_entry = {"size": list(im.size), "packed": im.packed_file is not None}
        if im.packed_file is not None and im.size[0] > 0 and im.size[1] > 0:
            n_vals = len(im.pixels)
            if n_vals > 0:
                arr = np.empty(n_vals, dtype=np.float32)
                im.pixels.foreach_get(arr)
                q = np.clip(np.rint(arr * 255.0), 0, 255).astype(np.uint8)
                im_entry["pixel_sha256"] = hashlib.sha256(q.tobytes()).hexdigest()
                im_entry["pixel_mean"] = [rfloat(v, 4) for v in arr.reshape(-1, 4).mean(axis=0)]
                im_entry["pixel_sample"] = [rfloat(v, 3) for v in arr[:16]]
        images[_id_key(im)] = im_entry

    collections = {}
    for c in sorted(bpy.data.collections, key=_id_key):
        collections[_id_key(c)] = {
            "objects": sorted(_id_key(o) for o in getattr(c, "objects", ())),
            "children": sorted(_id_key(ch) for ch in getattr(c, "children", ())),
            "hide_viewport": bool(getattr(c, "hide_viewport", False)),
            "hide_render": bool(getattr(c, "hide_render", False)),
        }

    actions = {}
    for a in sorted(bpy.data.actions, key=_id_key):
        fcurves = []
        for fc in sorted(getattr(a, "fcurves", ()), key=lambda f: (f.data_path, f.array_index)):
            kfs = []
            for kp in getattr(fc, "keyframe_points", ()):
                hl = getattr(kp, "handle_left", None)
                hr = getattr(kp, "handle_right", None)
                kfs.append([
                    rfloat(kp.co[0], 3),
                    rfloat(kp.co[1], 4),
                    getattr(kp, "interpolation", "BEZIER"),
                    getattr(kp, "handle_left_type", "AUTO"),
                    getattr(kp, "handle_right_type", "AUTO"),
                    [rfloat(hl[0], 3), rfloat(hl[1], 4)] if hl is not None else None,
                    [rfloat(hr[0], 3), rfloat(hr[1], 4)] if hr is not None else None,
                ])
            fcurves.append({
                "path": fc.data_path,
                "index": int(fc.array_index),
                "mute": bool(getattr(fc, "mute", False)),
                "extrapolation": getattr(fc, "extrapolation", "CONSTANT"),
                "keyframes": kfs,
            })
        actions[_id_key(a)] = {"fcurves": fcurves}

    libraries = sorted(
        (lib.name, os.path.basename(lib.filepath), bool(getattr(lib, "is_missing", False)))
        for lib in getattr(bpy.data, "libraries", ())
    )

    worlds = {}
    for w in sorted(getattr(bpy.data, "worlds", ()), key=_id_key):
        wnodes, wlinks, winputs, wprops = [], [], {}, {}
        if getattr(w, "use_nodes", False) and getattr(w, "node_tree", None):
            wnodes, wlinks, winputs, wprops = _serialize_node_tree(w.node_tree, "OUTPUT_WORLD")
        wcv = getattr(w, "cycles_visibility", None)
        worlds[_id_key(w)] = {
            "use_nodes": bool(getattr(w, "use_nodes", False)),
            "color": vec(getattr(w, "color", (0.05, 0.05, 0.05))),
            "cycles_visibility": {
                "camera": bool(getattr(wcv, "camera", True)),
                "diffuse": bool(getattr(wcv, "diffuse", True)),
                "glossy": bool(getattr(wcv, "glossy", True)),
                "transmission": bool(getattr(wcv, "transmission", True)),
                "scatter": bool(getattr(wcv, "scatter", True)),
            },
            "nodes": wnodes,
            "links": wlinks,
            "inputs": winputs,
            "props": wprops,
        }

    digest = {
        "scenes": scenes,
        "objects": objects,
        "meshes": meshes,
        "materials": materials,
        "worlds": worlds,
        "images": images,
        "collections": collections,
        "actions": actions,
        "libraries": libraries,
        "node_groups": sorted((ng.name, ng.type) for ng in bpy.data.node_groups),
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(digest, f, sort_keys=True, indent=2)


if __name__ == "__main__":
    main()
