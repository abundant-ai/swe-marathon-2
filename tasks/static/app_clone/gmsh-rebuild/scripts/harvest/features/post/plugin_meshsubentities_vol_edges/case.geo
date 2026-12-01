SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 0.5};
Cylinder(2) = {0.5, 0.5, -0.1, 0, 0, 0.7, 0.2};
BooleanDifference(3) = {Volume{1}; Delete;}{Volume{2}; Delete;};
Physical Point(1) = {1};
Physical Curve(2) = {1, 2};
Physical Surface(3) = {1};
Physical Volume(4) = {3};
Mesh.MeshSizeMax = 0.3;
Mesh 3;
Plugin(MeshSubEntities).InputDimension = 3;
Plugin(MeshSubEntities).InputPhysicalGroup = 4;
Plugin(MeshSubEntities).OuputDimension = 1;
Plugin(MeshSubEntities).OuputPhysicalGroup = 500;
Plugin(MeshSubEntities).Run;
Save "sub.msh";
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
