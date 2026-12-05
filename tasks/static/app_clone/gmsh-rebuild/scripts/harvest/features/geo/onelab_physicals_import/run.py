
import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.open("case.geo")
for n in sorted(gmsh.onelab.getNames("Gmsh/.*")):
    if "path" in n: continue
    print(n, [float(x) for x in gmsh.onelab.getNumber(n)], gmsh.onelab.getString(n))
gmsh.finalize()
