SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Point(10) = {0.5,0.5,0}; Point(11) = {1.5,0.5,0};
Line(10) = {10, 11};
Curve{10} In Surface{1};
Physical Curve(100) = {10};
Physical Point(101) = {10};
Physical Surface(1) = {1};
Mesh.MeshSizeMax = 0.1;
Mesh 2;
Plugin(Crack).Dimension = 1;
Plugin(Crack).PhysicalGroup = 100;
Plugin(Crack).OpenBoundaryPhysicalGroup = 101;
Plugin(Crack).NewPhysicalGroup = 200;
Plugin(Crack).NormalY = 1;
Plugin(Crack).NormalZ = 0;
Plugin(Crack).SwapOrientation = 1;
Plugin(Crack).DebugView = 1;
Plugin(Crack).Run;
Save "v_crack_2d_open_bnd_newphys.msh";
For i In {0:PostProcessing.NbViews-1}
  Save View[i] Sprintf("view_%g.pos", i);
EndFor
