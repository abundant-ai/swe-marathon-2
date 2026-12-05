"""Per-window visibility of model entities and views (needs the GUI)."""
import sys, gmsh
from _h import call, start

start(sys.argv[:1])
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1); gmsh.model.occ.synchronize()
gmsh.model.mesh.generate(2)
v = gmsh.view.add("v")
nt = gmsh.model.mesh.getNodes()[0]
gmsh.view.addHomogeneousModelData(v, 0, "", "NodeData", list(nt), [1.0] * len(nt))
call("model visibility per window", gmsh.model.setVisibilityPerWindow, 0)
call("model visibility per window 1", gmsh.model.setVisibilityPerWindow, 1, 0)
call("model visibility bad window", gmsh.model.setVisibilityPerWindow, 1, 7)
call("view visibility per window", gmsh.view.setVisibilityPerWindow, v, 0)
call("view visibility per window 1", gmsh.view.setVisibilityPerWindow, v, 1, 0)
call("view visibility bad window", gmsh.view.setVisibilityPerWindow, v, 1, 7)
call("view visibility bad view", gmsh.view.setVisibilityPerWindow, 99, 1)
call("visibility", gmsh.model.getVisibility, 3, 1)
call("view visible option", gmsh.view.option.getNumber, v, "Visible")
gmsh.fltk.update()
gmsh.write("window.png")
gmsh.finalize()
