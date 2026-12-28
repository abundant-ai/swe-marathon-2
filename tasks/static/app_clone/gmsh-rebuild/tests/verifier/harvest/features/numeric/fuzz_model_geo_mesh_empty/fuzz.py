"""Call every API function of one namespace with invalid arguments on a meshed model and record
how each one reports the problem: python3 fuzz.py NAMESPACE VARIANT, VARIANT being badtag
(non-existent tags), baddim (out-of-range dimensions and element types) or empty (empty
lists and strings, tag -1)."""
import sys, inspect, gmsh
from _h import call, start

ns, variant = sys.argv[1], sys.argv[2]
SKIP = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else set()
SKIP |= {"initialize", "finalize", "clear", "isInitialized", "run", "fltk", "setSizeCallback",
         "setNumberOfThreads", "CFUNCTYPE", "PYFUNCTYPE", "cast"}


def types_of(f):
    """Argument types from the "Types:" section of the API docstring."""
    t = {}
    for line in (f.__doc__ or "").split("Types:")[-1].splitlines():
        line = line.strip()
        if line.startswith("- `") and "': " in line:
            k, v = line[3:].split("': ", 1)
            t[k] = v
    return t


def value(name, typ, default):
    low = name.lower()
    tagish = low.endswith("tag") or low.endswith("tags") or low in ("tag1", "tag2", "step", "elementtype",
                                                                     "elementtypes", "ordering")
    dimish = low in ("dim", "indim", "dim1", "dim2", "facetype", "dims")
    bad = {"badtag": 0, "baddim": 1, "empty": 2}[variant]
    if typ in ("pointer", "command line arguments") or typ.startswith("vector of vectors of pairs"):
        return None
    if typ == "boolean":
        return default if isinstance(default, bool) else True
    if typ in ("integer", "size"):
        if dimish:
            return (2 if low != "facetype" else 3, 7, -1)[bad]
        if tagish:
            return (9999, -7, -1 if typ == "integer" else 0)[bad]
        if isinstance(default, int):
            return default
        return (2, -3, 0)[bad] if typ == "integer" else (1, 0, 0)[bad]
    if typ == "double":
        return default if isinstance(default, float) and bad == 0 else (0.5, -1.0, 0.0)[bad]
    if typ == "string":
        return ("nosuch", "Foo", "")[bad]
    if typ == "vector of pairs of integers":
        return ([(2, 9999)], [(7, 1)], [])[bad]
    if typ in ("vector of integers", "vector of sizes"):
        if dimish:
            return ([2], [7], [])[bad]
        return ([9999], [-2] if typ == "vector of integers" else [0], [])[bad]
    if typ == "vector of doubles":
        return ([0.5], [0.5, -1.0], [])[bad]
    if typ == "vector of strings":
        return (["nosuch"], ["Foo", ""], [])[bad]
    if typ.startswith("vector of vectors"):
        inner = "doubles" if "doubles" in typ else "ints"
        return ([[0.5 if inner == "doubles" else 9999]], [[]], [])[bad]
    return None


start(sys.argv[:1])
gmsh.option.setNumber("General.Terminal", 0)
occ = gmsh.model.occ
occ.addBox(0, 0, 0, 1, 1, 1); occ.addSphere(2, 0, 0, 0.5); occ.synchronize()
gmsh.model.addPhysicalGroup(3, [1], 1, "box"); gmsh.model.addPhysicalGroup(2, [1, 2], 2)
gmsh.option.setNumber("Mesh.MeshSizeMax", 0.5)
gmsh.model.mesh.generate(3)
v = gmsh.view.add("v")
nt = gmsh.model.mesh.getNodes()[0]
gmsh.view.addHomogeneousModelData(v, 0, "", "NodeData", list(nt), [1.0] * len(nt))
gmsh.option.setNumber("General.Terminal", 1)
obj = gmsh
for part in ns.split(".")[1:] if ns.startswith("gmsh") else ns.split("."):
    obj = getattr(obj, part)
for fname, f in sorted(inspect.getmembers(obj, inspect.isfunction)):
    if fname.startswith("_") or "_" in fname or fname in SKIP:   # snake_case aliases
        continue
    sig = inspect.signature(f)
    if not sig.parameters:
        continue
    types = types_of(f)
    args = [value(p.name, types.get(p.name, ""), p.default) for p in sig.parameters.values()]
    if any(a is None for a in args):
        continue
    call(f"{ns}.{fname}{tuple(args)}", f, *args)
print("still alive; entities:", len(gmsh.model.getEntities()), "has_nodes:",
      len(gmsh.model.mesh.getNodes()[0]) > 0, "views:", len(gmsh.view.getTags()))
gmsh.finalize()
