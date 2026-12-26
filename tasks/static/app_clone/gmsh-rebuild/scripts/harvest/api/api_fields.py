"""Every mesh size field type, as background mesh on a 2D and a 3D model."""
import math
import gmsh
from _h import call, start

start()
m, f = gmsh.model, gmsh.model.mesh.field


def _check_nodes(dim):
    nt, coords, _ = m.mesh.getNodes()
    n = len(nt)
    if n == 0:
        return "empty"
    if len(coords) != 3 * n:
        return "bad_len"
    vals = [float(x) for x in coords]
    if not all(math.isfinite(x) for x in vals):
        return "nonfinite"
    xs, ys, zs = vals[0::3], vals[1::3], vals[2::3]
    ok = (
        min(xs) >= -1e-4 and max(xs) <= 1.0 + 1e-4 and (max(xs) - min(xs)) >= 0.99
        and min(ys) >= -1e-4 and max(ys) <= 1.0 + 1e-4 and (max(ys) - min(ys)) >= 0.99
    )
    if dim == 3:
        ok = ok and min(zs) >= -1e-4 and max(zs) <= 1.0 + 1e-4 and (max(zs) - min(zs)) >= 0.99
    else:
        ok = ok and max(abs(z) for z in zs) <= 1e-4
    return "ok" if ok else "bad_bbox"
SET = {
    "Ball": {"Radius": 0.3, "VIn": 0.02, "VOut": 0.2, "XCenter": 0.5, "YCenter": 0.5},
    "Box": {"VIn": 0.02, "VOut": 0.2, "XMin": 0.3, "XMax": 0.6, "YMin": 0.3, "YMax": 0.6, "ZMax": 1, "Thickness": 0.2},
    "Constant": {"VIn": 0.03, "VOut": 0.2, "SurfacesList": [1]},
    "Cylinder": {"Radius": 0.3, "VIn": 0.03, "VOut": 0.2, "XCenter": 0.5, "YCenter": 0.5, "ZAxis": 1},
    "Distance": {"PointsList": [1], "CurvesList": [1], "Sampling": 50},
    "Extend": {"CurvesList": [1], "DistMax": 0.5, "SizeMax": 0.2, "Power": 2},
    "Frustum": {"InnerR1": 0, "InnerR2": 0, "OuterR1": 0.3, "OuterR2": 0.5, "InnerV1": 0.02, "InnerV2": 0.05, "OuterV1": 0.1, "OuterV2": 0.2, "X2": 1, "Y2": 1},
    "MathEval": {"F": "0.02 + 0.2*x*y"},
    "MathEvalAniso": {"M11": "100", "M22": "1000", "M33": "100", "M12": "0", "M13": "0", "M23": "0"},
    "Param": {"FX": "x", "FY": "y", "FZ": "z"},
    "AutomaticMeshSizeField": {"hMin": 0.01, "hMax": 0.2},
    "AttractorAnisoCurve": {"CurvesList": [1], "DistMin": 0.05, "DistMax": 0.3, "SizeMinNormal": 0.01, "SizeMaxNormal": 0.1, "SizeMinTangent": 0.05, "SizeMaxTangent": 0.2},
    "BoundaryLayer": {"CurvesList": [1, 2], "Size": 0.005, "Ratio": 1.3, "Thickness": 0.05, "Quads": 1, "PointsList": [1, 2], "FanPointsList": [2]},
    "Structured": {"FileName": "nofile.bin"},
    "LonLat": {}, "ExternalProcess": {"CommandLine": "nothing"}, "PostView": {"ViewIndex": 0},
    "Octree": {}, "Restrict": {"CurvesList": [1], "SurfacesList": [1]},
    "Gradient": {"Kind": 3, "Delta": 0.01}, "Laplacian": {"Delta": 0.01}, "MaxEigenHessian": {"Delta": 0.01},
    "Mean": {"Delta": 0.01}, "Curvature": {"Delta": 0.01},
    "Threshold": {"DistMin": 0.05, "DistMax": 0.3, "SizeMin": 0.01, "SizeMax": 0.1, "Sigmoid": 1, "StopAtDistMax": 1},
    "Min": {}, "Max": {}, "MinAniso": {}, "IntersectAniso": {},
}
NEEDS_IN = {"LonLat", "Octree", "Restrict", "Gradient", "Laplacian", "MaxEigenHessian", "Mean", "Curvature", "Threshold", "Param"}
NEEDS_LIST = {"Min", "Max", "MinAniso", "IntersectAniso"}
for model, dim in [("2d", 2), ("3d", 3)]:
    for typ, opts in SET.items():
        print("=====", model, typ, flush=True)
        gmsh.clear(); m.add(typ)
        if dim == 2:
            gmsh.model.occ.addRectangle(0, 0, 0, 1, 1)
        else:
            gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
        gmsh.model.occ.synchronize()
        if typ == "PostView":
            gmsh.merge("view1.pos")
        base = None
        if typ in NEEDS_IN or typ in NEEDS_LIST:
            base = f.add("Distance"); f.setNumbers(base, "PointsList", [1])
            if typ == "Threshold":
                pass
            else:
                me = f.add("MathEval"); f.setString(me, "F", "0.05 + 0.1*x"); base = me if typ not in ("Threshold",) else base
        k = call("add", f.add, typ)
        for name, v in opts.items():
            if isinstance(v, list):
                call(f"set {name}", f.setNumbers, k, name, v)
            elif isinstance(v, str):
                call(f"set {name}", f.setString, k, name, v)
            else:
                call(f"set {name}", f.setNumber, k, name, v)
        if typ in NEEDS_IN and base is not None:
            call("InField", f.setNumber, k, "InField", base)
        if typ in NEEDS_LIST:
            b2 = f.add("Constant"); f.setNumber(b2, "VIn", 0.05)
            call("FieldsList", f.setNumbers, k, "FieldsList", [base, b2])
        call("type", f.getType, k) if hasattr(f, "getType") else None
        call("list", f.list) if hasattr(f, "list") else None
        if typ == "BoundaryLayer":
            call("asbl", f.setAsBoundaryLayer, k)
        else:
            call("asbg", f.setAsBackgroundMesh, k)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
        gmsh.option.setNumber("Mesh.MeshSizeMin", 0.005)
        gmsh.option.setNumber("General.Terminal", 0)
        call("gen", m.mesh.generate, dim)
        gmsh.option.setNumber("General.Terminal", 1)
        call("nodes_ok", _check_nodes, dim)
        call("types", m.mesh.getElementTypes)
gmsh.finalize()
