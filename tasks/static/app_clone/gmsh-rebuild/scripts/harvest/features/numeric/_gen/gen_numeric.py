import os, shutil, sys
SRC = os.path.dirname(os.path.abspath(__file__)) + "/numsrc"
OUT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
cases = []
def case(cid, script, args="", extra=("_h.py",), kind="py"):
    cases.append((cid, script, args, extra, kind))
M = ("_h.py", "_m.py")
FAMS = ["pnt", "lin", "tri", "qua", "tet", "hex", "pri", "pyr"]
for f in FAMS:
    for g in ("lag", "h1", "hcurl"):
        case(f"basis_{f}_{g}_o1", "basis.py", f"{f} {g} 1", M)
for f in ["tri", "qua", "tet", "hex", "pri"]:
    for g in ("h1", "hcurl"):
        case(f"basis_{f}_{g}_o2", "basis.py", f"{f} {g} 2", M)
case("basis_tet_h1_o3", "basis.py", "tet h1 3", M)
case("basis_qua_hcurl_o3", "basis.py", "qua hcurl 3", M)
case("basis_pyr_lag_o2", "basis.py", "pyr lag 2", M)
case("basis_tri_badspace", "basis.py", "tri bad 1", M)
case("basis_pyr_badspace", "basis.py", "pyr bad 1", M)
for f in FAMS:
    case(f"intpts_{f}", "intpts.py", f, M)
for f in ["lin", "tri", "qua", "tet", "hex", "pri", "pyr"]:
    for o in range(1, 6):
        case(f"jac_{f}_o{o}", "jac.py", f"{f} {o}", M)
for f, o in [("tri", 3), ("tri", 4), ("tri", 5), ("qua", 2), ("qua", 3), ("qua", 4), ("qua", 5), ("tet", 3),
             ("hex", 2), ("hex", 3), ("pri", 2), ("pyr", 2)]:
    case(f"jac_{f}_o{o}_incomplete", "jac.py", f"{f} {o} incomplete", M)
for f, o in [("lin", 9), ("tri", 8), ("tri", 10), ("qua", 7)]:
    case(f"jac_{f}_o{o}", "jac.py", f"{f} {o}", M)
for f in ["tri", "qua", "tet", "hex", "pri", "pyr"]:
    for o in (2, 3, 4):
        if f == "pri" and o >= 3:
            continue
        case(f"amq_{f}_o{o}", "amq.py", f"{f} {o}", M)
case("amq_lin_o3", "amq.py", "lin 3", M)
case("amq_tet_o5", "amq.py", "tet 5", M)
for f, o in [("tri", 2), ("qua", 3), ("tet", 2), ("hex", 3), ("pyr", 2), ("pri", 2)]:
    case(f"amq_{f}_o{o}_coarse", "amq.py", f"{f} {o} coarse", M)
for f, o in [("tri", 4), ("qua", 3), ("hex", 2), ("pri", 2), ("pyr", 2), ("tet", 3)]:
    case(f"amq_{f}_o{o}_incomplete", "amq.py", f"{f} {o} incomplete", M)
for f in FAMS + ["misc"]:
    case(f"elemtypes_{f}", "elemtypes.py", f)
full = ["model", "model.mesh", "model.geo", "model.occ", "view"]
light = ["gmsh", "model.mesh.field", "model.geo.mesh", "view.option", "plugin", "option", "parser", "onelab", "algorithm"]
for ns in full + light:
    for v in (["badtag", "baddim", "empty"] if ns in full else ["badtag", "empty"]):
        skip = ""
        if ns == "view":
            # getModelData on an unknown view throws through the C API (abort); in the badtag
            # variant, view 9999 created by add() makes addListDataString segfault
            skip = " getModelData,add" if v == "badtag" else " getModelData"
        case(f"fuzz_{ns.replace('.', '_')}_{v}", "fuzz.py", f"{ns} {v}{skip}")
case("api_entities", "api_entities.py")
case("api_mesh_edit", "api_mesh_edit.py")
for o in (1, 2, 3):
    case(f"api_periodic_o{o}", "api_periodic.py", str(o))
case("api_misc_extra", "api_misc_extra.py")
case("api_window", "api_window.py", kind="gui")
case("capi_prealloc", "capi_prealloc.py")
case("distance_pde_2d", "distance.py", "2")
case("distance_pde_3d", "distance.py", "3")
if os.path.isdir(OUT):
    for d in os.listdir(OUT):
        if os.path.isdir(os.path.join(OUT, d)):
            shutil.rmtree(os.path.join(OUT, d))
for cid, script, args, extra, kind in cases:
    d = os.path.join(OUT, cid)
    os.makedirs(d)
    for f in (script,) + tuple(extra):
        shutil.copy(os.path.join(SRC, f), d)
    open(os.path.join(d, "cmd"), "w").write(f"python3 {script} {args}".rstrip() + "\n")
    open(os.path.join(d, "kind"), "w").write(kind + "\n")
print(len(cases), "cases")
