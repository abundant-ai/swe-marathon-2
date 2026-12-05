SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
Point(100) = {0.5,0.5,0.5};
Point{100} In Volume{1};
Field[1] = Constant; Field[1].VIn = 0.05; Field[1].VOut = 0.3; Field[1].SurfacesList = {1}; Field[1].PointsList = {100};
Field[1].IncludeBoundary = 1; Field[1].IncludeEmbedded = 1;
Background Field = 1;
