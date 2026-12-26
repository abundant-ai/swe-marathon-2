"""Post-processing views through the API: model data, list data, strings, probes, plugins, writes."""
import gmsh
from _h import call, start

start()
m, v = gmsh.model, gmsh.view
m.add("view_cube")
gmsh.model.occ.addBox(0, 0, 0, 1, 1, 1)
gmsh.model.occ.synchronize()
for _, ctag in m.getEntities(1):
    m.mesh.setTransfiniteCurve(ctag, 5)
for _, stag in m.getEntities(2):
    m.mesh.setTransfiniteSurface(stag)
m.mesh.setTransfiniteVolume(1)
m.mesh.generate(3)
nt, nx, _ = m.mesh.getNodes()
et, etags, en = m.mesh.getElements(3)
t1 = call("add", v.add, "nodedata")
for step in range(3):
    call(f"addModelData{step}", v.addModelData, t1, step, "", "NodeData", list(nt), [[float(nx[3 * i]) * (step + 1)] for i in range(len(nt))], step * 0.1, 1)
t2 = v.add("elementdata")
call("addHomogeneous", v.addHomogeneousModelData, t2, 0, "", "ElementData", list(etags[0]), [float(i) for i in range(len(etags[0]))], 0, 1)
t3 = v.add("elementnodedata")
call("addEN", v.addModelData, t3, 0, "", "ElementNodeData", list(etags[0])[:50], [[1.0, 2.0, 3.0, 4.0]] * 50)
t4 = v.add("vector")
call("addvec", v.addHomogeneousModelData, t4, 0, "", "NodeData", list(nt), [float(c) for c in nx], 0, 3)
call("getModelData", v.getModelData, t1, 1)
call("getHomogeneous", v.getHomogeneousModelData, t2, 0)
call("getTags", v.getTags)
call("getIndex", v.getIndex, t1)
t5 = v.add("list")
call("addList", v.addListData, t5, "ST", 2, [0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 2, 3, 0, 1, 1, 0, 0, 0, 0, 0, 0, 1, 2, 3])
call("addListStr", v.addListDataString, t5, [0.5, 0.5, 0], ["label"], ["Font", "Helvetica"])
call("addListStr2d", v.addListDataString, t5, [20, 30], ["screen text"])
call("getList", v.getListData, t5)
call("getListStr2", v.getListDataStrings, t5, 2)
call("getListStr3", v.getListDataStrings, t5, 3)
call("interp", v.setInterpolationMatrices, t5, "Triangle", 3, [1, -1, -1, 0, 1, 0, 0, 0, 1], [0, 0, 0, 1, 0, 0, 0, 1, 0])
call("alias", v.addAlias, t1, False, -1)
call("combineTS", v.combine, "steps", "all", True, True)
call("combineEl", v.combine, "elements", "all", False, False)
call("probe", v.probe, t1, 0.5, 0.5, 0.5)
call("probeStep", v.probe, t1, 0.1, 0.1, 0.1, 1, -1, True, 0.0)
call("probeGrad", v.probe, t1, 0.3, 0.2, 0.1, -1, -1, True)
for opt, val in [("IntervalsType", 3), ("NbIso", 15), ("RangeType", 2), ("CustomMax", 4), ("SaturateValues", 1), ("Explode", 0.8), ("TimeStep", 1)]:
    call(f"opt{opt}", v.option.setNumber, t1, opt, val)
call("getopt", v.option.getNumber, t1, "NbIso")
call("setstr", v.option.setString, t1, "Name", "renamed")
call("getstr", v.option.getString, t1, "Name")
call("color", v.option.setColor, t1, "Points", 10, 20, 30, 255)
call("getcolor", v.option.getColor, t1, "Points")
call("copyopt", v.option.copy, t1, t2)
for k, name in enumerate(["CutPlane", "Isosurface", "Skin", "MathEval", "Integrate", "MinMax", "Gradient", "Smooth", "Probe", "CutSphere", "CutBox", "Annotate"]):
    call(f"plugin_view_{name}", gmsh.plugin.setNumber, name, "View", 0)
    if name == "MathEval":
        call("plugin_str", gmsh.plugin.setString, name, "Expression0", "v0*2+x")
    if name == "CutPlane":
        call("plugin_A", gmsh.plugin.setNumber, name, "A", 1); call("plugin_D", gmsh.plugin.setNumber, name, "D", -0.5)
    if name == "Isosurface":
        call("plugin_val", gmsh.plugin.setNumber, name, "Value", 0.5)
    call(f"plugin_run_{name}", gmsh.plugin.run, name)
call("tags2", v.getTags)
for i, tag in enumerate(v.getTags()):
    for ext in ["pos", "msh", "txt"]:
        call(f"write{tag}.{ext}", v.write, tag, f"view{tag}.{ext}")
call("write_append", v.write, t1, "all.pos", True)
gmsh.option.setNumber("PostProcessing.SaveMesh", 0)
call("write_nomesh", v.write, t1, "nomesh.msh")
call("remove", v.remove, t5)
call("tags3", v.getTags)
gmsh.merge("view5.msh"); gmsh.merge("view1.pos")
call("tags4", v.getTags)
for tag in v.getTags()[-2:]:
    call(f"model data {tag}", v.getListData, tag)
gmsh.finalize()
