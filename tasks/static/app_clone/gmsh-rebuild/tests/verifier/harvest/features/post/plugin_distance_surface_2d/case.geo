SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Disk(2) = {0.5, 0.5, 0, 0.2};
BooleanDifference(3) = {Surface{1}; Delete;}{Surface{2}; Delete;};
Physical Point(1) = {1};
Physical Curve(2) = {5};
Physical Surface(3) = {3};
Mesh.MeshSizeMax = 0.15;
Mesh 2;
Plugin(Distance).PhysicalLine = 2;
Plugin(Distance).MinScale = 1;
Plugin(Distance).MaxScale = 0.5;
Plugin(Distance).Run;
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
