import gmsh, sys
gmsh.initialize(sys.argv)
gmsh.option.setNumber('General.Terminal', 1)

open('m.geo', 'w').write('lc = DefineNumber[0.12];\nPoint(1)={0,0,0,lc}; Point(2)={2,0,0,lc}; Point(3)={2,1,0,lc}; Point(4)={0,1,0,lc};\nLine(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};\nPoint(5)={0.6,0.5,0,lc}; Point(6)={0.8,0.5,0,lc}; Point(7)={0.6,0.7,0,lc};\nPoint(8)={0.4,0.5,0,lc}; Point(9)={0.6,0.3,0,lc};\nCircle(5)={6,5,7}; Circle(6)={7,5,8}; Circle(7)={8,5,9}; Circle(8)={9,5,6};\nCurve Loop(1)={1,2,3,4}; Curve Loop(2)={5,6,7,8};\nPlane Surface(1)={1,2};\nPhysical Curve("wall")={5,6,7,8}; Physical Curve("outer")={1,2,3,4}; Physical Surface("fluid")={1};\n')
gmsh.merge('m.geo')
v = gmsh.view.add('size')
gmsh.view.addListData(v, 'ST', 2, [0,2,2, 0,0,1, 0,0,0, 0.01,0.2,0.2, 0,2,0, 0,1,1, 0,0,0, 0.01,0.2,0.05])
print('view tags', gmsh.view.getTags())
f = gmsh.model.mesh.field.add('PostView')
gmsh.model.mesh.field.setNumber(f, 'ViewTag', v)
gmsh.model.mesh.field.setNumber(f, 'UseClosest', 1)
gmsh.model.mesh.field.setAsBackgroundMesh(f)
gmsh.option.setNumber('Mesh.MeshSizeExtendFromBoundary', 0)
gmsh.model.mesh.generate(2)
gmsh.write('out.msh')

gmsh.finalize()
