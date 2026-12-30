#!/usr/bin/env python3
"""Canonical structural digest of a .blend file, executed inside gold Blender with --disable-autoexec.

Usage:
  /opt/gold/blender -b --factory-startup -Y --threads 1 --python-exit-code 1 \
      --python blend_inspect.py -- <input.blend> <output.json>
"""
from __future__ import annotations

import hashlib
import json
import sys

import bpy
import numpy as np


def rfloat(v: float, ndigits: int = 5) -> float:
    return round(float(v), ndigits)


def vec(seq) -> list[float]:
    return [rfloat(x) for x in seq]


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    blend_path, out_path = argv[0], argv[1]
    bpy.ops.wm.open_mainfile(filepath=blend_path, load_ui=False)

    dg = bpy.context.evaluated_depsgraph_get()
    scenes = {}
    for sc in sorted(bpy.data.scenes, key=lambda s: s.name):
        scenes[sc.name] = {
            "frame_start": sc.frame_start,
            "frame_end": sc.frame_end,
            "frame_current": sc.frame_current,
            "render_engine": sc.render.engine,
            "res": [sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage],
            "view_layers": sorted(vl.name for vl in sc.view_layers),
            "objects": sorted(o.name for o in sc.objects),
        }

    objects = {}
    for o in sorted(bpy.data.objects, key=lambda x: x.name):
        ev = o.evaluated_get(dg)
        entry = {
            "type": o.type,
            "location": vec(o.location),
            "rotation_euler": vec(o.rotation_euler),
            "scale": vec(o.scale),
            "modifiers": [(m.name, m.type) for m in o.modifiers],
            "constraints": [(c.name, c.type) for c in o.constraints],
            "idprops": {
                k: (list(o[k]) if hasattr(o[k], "to_list") else o[k])
                for k in sorted(o.keys())
                if k != "_RNA_UI" and (isinstance(o[k], (int, float, str, bool)) or hasattr(o[k], "to_list"))
            },
        }
        if o.type == "MESH":
            me = ev.to_mesh()
            xs = [v.co.x for v in me.vertices] or [0.0]
            ys = [v.co.y for v in me.vertices] or [0.0]
            zs = [v.co.z for v in me.vertices] or [0.0]
            entry["mesh"] = {
                "verts": len(me.vertices),
                "edges": len(me.edges),
                "polys": len(me.polygons),
                "bbox": [rfloat(min(xs)), rfloat(max(xs)), rfloat(min(ys)), rfloat(max(ys)), rfloat(min(zs)), rfloat(max(zs))],
                "materials": [m.name if m else None for m in me.materials],
                "uv_layers": sorted(u.name for u in me.uv_layers),
            }
            ev.to_mesh_clear()
        objects[o.name] = entry

    materials = {}
    for m in sorted(bpy.data.materials, key=lambda x: x.name):
        nodes = sorted((n.type, n.name) for n in m.node_tree.nodes) if (m.use_nodes and m.node_tree) else []
        materials[m.name] = {"use_nodes": bool(m.use_nodes), "nodes": nodes}

    images = {}
    for im in sorted(bpy.data.images, key=lambda x: x.name):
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
        images[im.name] = im_entry

    digest = {
        "scenes": scenes,
        "objects": objects,
        "materials": materials,
        "images": images,
        "collections": sorted(c.name for c in bpy.data.collections),
        "actions": sorted(a.name for a in bpy.data.actions),
        "node_groups": sorted((ng.name, ng.type) for ng in bpy.data.node_groups),
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(digest, f, sort_keys=True, indent=2)


if __name__ == "__main__":
    main()
