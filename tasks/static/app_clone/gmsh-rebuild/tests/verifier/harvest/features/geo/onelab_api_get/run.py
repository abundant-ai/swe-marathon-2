
import gmsh, json, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)
gmsh.open("case.geo")
names = gmsh.onelab.getNames()
for n in sorted(names):
    if "path" in n: continue
    v = gmsh.onelab.getNumber(n)
    print(n, [float(x) for x in v] if len(v) else gmsh.onelab.getString(n))
d = json.loads(gmsh.onelab.get())
for p in sorted(d["onelab"]["parameters"], key=lambda p: p["name"]):
    p.pop("clients", None)
    if "path" in p["name"]: continue
    print(json.dumps(p, sort_keys=True))
gmsh.onelab.setNumber("Parameters/2b", [3])
gmsh.onelab.setString("Parameters/9t", ["changed"])
gmsh.open("case.geo")
gmsh.onelab.clear("Parameters/1a")
print(sorted(gmsh.onelab.getNames("Parameters/.*")))
gmsh.finalize()
