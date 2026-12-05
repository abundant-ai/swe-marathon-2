SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Rectangle(10) = {0.2, 0.2, 0.5, 0.5, 0.5};
Surface{10} In Volume{1};
Physical Surface(10) = {10};
Physical Volume(1) = {1};
Mesh.MeshSizeMax = 0.3;
Mesh 3;
Plugin(Crack).Dimension = 2;
Plugin(Crack).PhysicalGroup = 10;
Plugin(Crack).NewPhysicalGroup = 30;
Plugin(Crack).DebugView = 1;
Plugin(Crack).Run;
Save "crack.msh";
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
