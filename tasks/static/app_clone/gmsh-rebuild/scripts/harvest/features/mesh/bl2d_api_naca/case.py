import sys
import gmsh

gmsh.initialize(sys.argv)
gmsh.option.setNumber("General.Terminal", 1)

gmsh.model.add("bl")
with open("naca.geo", "w") as fh:
    fh.write(
        '// NACA 0012 in a box\nN = 25; lcf = 0.2; lcw = 0.03;\nFor i In {0:N-1}\n'
        '  x = 0.5*(1-Cos(Pi*i/(N-1)));\n'
        '  yt = 0.6*(0.2969*Sqrt(x)-0.1260*x-0.3516*x^2+0.2843*x^3-0.1015*x^4);\n'
        '  Point(100+i) = {x, yt, 0, lcw};\n  If(i > 0)\n    Point(200+i) = {x, -yt, 0, lcw};\n'
        '  EndIf\nEndFor\nSpline(1) = {100:100+N-1};\nSpline(2) = {100, 201:200+N-1};\n'
        'Line(3) = {100+N-1, 200+N-1};\nPoint(1)={-1,-1,0,lcf}; Point(2)={2.5,-1,0,lcf}; '
        'Point(3)={2.5,1,0,lcf}; Point(4)={-1,1,0,lcf};\nLine(11)={1,2}; Line(12)={2,3}; '
        'Line(13)={3,4}; Line(14)={4,1};\nCurve Loop(1)={11,12,13,14}; Curve Loop(2)={1,3,-2};\n'
        'Plane Surface(1)={1,2};\nPhysical Curve("airfoil")={1,2,3}; Physical Surface("air")={1};\n'
    )
gmsh.merge("naca.geo")
f = gmsh.model.mesh.field.add("BoundaryLayer")
gmsh.model.mesh.field.setNumbers(f, "CurvesList", [1, 2, 3])
gmsh.model.mesh.field.setNumbers(f, "FanPointsList", [124, 224])
gmsh.model.mesh.field.setNumber(f, "Size", 0.002)
gmsh.model.mesh.field.setNumber(f, "Ratio", 1.25)
gmsh.model.mesh.field.setNumber(f, "Thickness", 0.03)
gmsh.model.mesh.field.setNumber(f, "Quads", 1)
gmsh.model.mesh.field.setAsBoundaryLayer(f)
gmsh.model.mesh.generate(2)
for t in gmsh.model.mesh.getElementTypes(2):
    print(gmsh.model.mesh.getElementProperties(t)[0], len(gmsh.model.mesh.getElementsByType(t)[0]) > 0)
gmsh.write("out.msh")

gmsh.finalize()
