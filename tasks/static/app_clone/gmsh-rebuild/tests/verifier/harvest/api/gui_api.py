"""The GUI through the API: windows, tree, status, redraws and image output."""
import gmsh
from _h import call, start

start()
gmsh.open("t5.geo"); gmsh.model.mesh.generate(2)
call("isAvailable", gmsh.fltk.isAvailable)
call("init", gmsh.fltk.initialize)
call("update", gmsh.fltk.update)
call("status", gmsh.fltk.setStatusMessage, "hello", True)
call("context", gmsh.fltk.showContextWindow, 2, 1)
call("openTree", gmsh.fltk.openTreeItem, "0Modules/Mesh")
call("closeTree", gmsh.fltk.closeTreeItem, "0Modules/Mesh")
call("lock", gmsh.fltk.lock); call("unlock", gmsh.fltk.unlock)
call("awake", gmsh.fltk.awake, "update")
call("draw", gmsh.graphics.draw)
call("wait", gmsh.fltk.wait, 0.01)
for f in ["png", "jpg", "svg", "pdf", "eps", "ppm", "gif"]:
    call("write " + f, gmsh.write, "win." + f)
gmsh.option.setNumber("General.Trackball", 0)
gmsh.option.setNumber("General.RotationX", 30)
gmsh.option.setNumber("General.RotationY", 20)
gmsh.merge("view1.pos")
call("draw2", gmsh.graphics.draw)
call("write rot", gmsh.write, "rot.png")
# split windows last: Gmsh's PDF/EPS output crashes in Mesa once the window is split
call("split h", gmsh.fltk.splitCurrentWindow, "h", 0.5)
call("current", gmsh.fltk.setCurrentWindow, 1)
call("split v", gmsh.fltk.splitCurrentWindow, "v", 0.3)
call("draw3", gmsh.graphics.draw)
call("write split", gmsh.write, "split.png")
call("split u", gmsh.fltk.splitCurrentWindow, "u")
call("finalize", gmsh.fltk.finalize)
gmsh.finalize()
