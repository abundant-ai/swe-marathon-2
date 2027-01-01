#!/usr/bin/env python3
"""Canonical structural digest of an FBX file via gold Blender import (--disable-autoexec).

Usage:
  /opt/gold/blender -b --factory-startup -Y --threads 1 --python-exit-code 1 \
      --python fbx_inspect.py -- <input.fbx> <output.json>
"""
from __future__ import annotations

import json
import sys

import bpy


def rfloat(v: float, ndigits: int = 4) -> float:
    return round(float(v), ndigits)


def _canonical_mesh(me) -> dict:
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
        ax, ay, az = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        bx, by, bz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx_sum += ay * bz - az * by
        ny_sum += az * bx - ax * bz
        nz_sum += ax * by - ay * bx
        signed_vol += (
            p0[0] * (p1[1] * p2[2] - p1[2] * p2[1])
            + p0[1] * (p1[2] * p2[0] - p1[0] * p2[2])
            + p0[2] * (p1[0] * p2[1] - p1[1] * p2[0])
        ) / 6.0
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
    if len(tris) <= 32:
        tri_sample = tris
    else:
        step = (len(tris) - 1) / 23.0
        tri_sample = [tris[round(i * step)] for i in range(24)]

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
        "tri_sample": [[t[0], list(t[1]), list(t[2]), list(t[3])] for t in tri_sample],
        "materials": [m.name if m else None for m in getattr(me, "materials", ())],
        "uv_layers": sorted(u.name for u in uv_layers),
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    fbx_path, out_path = argv[0], argv[1]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=fbx_path)

    dg = bpy.context.evaluated_depsgraph_get()
    objects = []
    for o in sorted(bpy.data.objects, key=lambda x: (x.type, x.name)):
        ev = o.evaluated_get(dg)
        entry: dict = {
            "name": o.name,
            "type": o.type,
            "location": [rfloat(v) for v in o.location],
            "rotation_euler": [rfloat(v) for v in o.rotation_euler],
            "scale": [rfloat(v) for v in o.scale],
        }
        if o.type == "MESH":
            me = ev.to_mesh()
            entry["mesh"] = _canonical_mesh(me)
            ev.to_mesh_clear()
        objects.append(entry)

    materials = {}
    for m in sorted(bpy.data.materials, key=lambda x: x.name):
        entry_m: dict = {"use_nodes": bool(m.use_nodes)}
        if m.use_nodes and m.node_tree:
            bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf and "Base Color" in bsdf.inputs:
                entry_m["base_color"] = [rfloat(c, 3) for c in bsdf.inputs["Base Color"].default_value]
        materials[m.name] = entry_m

    digest = {"objects": objects, "materials": materials}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(digest, f, sort_keys=True, indent=2)


if __name__ == "__main__":
    main()
