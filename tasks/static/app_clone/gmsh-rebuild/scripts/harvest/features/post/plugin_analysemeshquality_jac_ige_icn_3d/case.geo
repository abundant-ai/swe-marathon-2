SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 0.5};
Cylinder(2) = {0.5, 0.5, -0.1, 0, 0, 0.7, 0.2};
BooleanDifference(3) = {Volume{1}; Delete;}{Volume{2}; Delete;};
Physical Point(1) = {1};
Physical Curve(2) = {1, 2};
Physical Surface(3) = {1};
Physical Volume(4) = {3};
Mesh.MeshSizeMax = 0.3;
Mesh.ElementOrder = 2;
Mesh.MeshSizeMax = 0.5;
Mesh 3;
Plugin(AnalyseMeshQuality).JacobianDeterminant = 1;
Plugin(AnalyseMeshQuality).IGEMeasure = 1;
Plugin(AnalyseMeshQuality).ICNMeasure = 1;
Plugin(AnalyseMeshQuality).CreateView = 1;
Plugin(AnalyseMeshQuality).DimensionOfElements = 3;
Plugin(AnalyseMeshQuality).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
