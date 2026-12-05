Point(1) = {0, 0, 0}; Point(2) = {2, 0, 0}; Point(3) = {2, 1, 0}; Point(4) = {0, 1, 0};
Point(5) = {0.5, 0.5, 0}; Point(6) = {1.5, 0.5, 0}; Point(7) = {0, 0.5, 0};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 7}; Line(8) = {7, 1};
Line(5) = {5, 6}; Line(6) = {7, 5};
Curve Loop(1) = {1, 2, 3, 4, 8};
Plane Surface(1) = {1};
Line{5, 6} In Surface{1};
Physical Curve(10) = {5, 6};
Physical Point(11) = {7};
Physical Surface(12) = {1};
Mesh.MeshSizeMax = 0.2;
Mesh 2;
Plugin(Crack).Dimension = 1;
Plugin(Crack).PhysicalGroup = 10;
Plugin(Crack).OpenBoundaryPhysicalGroup = 11;
Plugin(Crack).NormalX = 0;
Plugin(Crack).NormalY = 1;
Plugin(Crack).NormalZ = 0;
Plugin(Crack).NewPhysicalGroup = 20;
Plugin(Crack).DebugView = 1;
Plugin(Crack).Run;
Save "crack.msh";
For i In {0:PostProcessing.NbViews-1}
  Printf("view %g: %g steps, min %g max %g", i, View[i].NbTimeStep, View[i].Min, View[i].Max);
  Save View[i] Sprintf("out_%g.pos", i);
EndFor
