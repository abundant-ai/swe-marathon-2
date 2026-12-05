SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Field[1] = Distance; Field[1].SurfacesList = {7}; Field[1].Sampling = 20;
Field[2] = Threshold; Field[2].InField = 1; Field[2].SizeMin = 0.04; Field[2].SizeMax = 0.3; Field[2].DistMin = 0.02; Field[2].DistMax = 0.4;
Background Field = 2;
Mesh.MeshSizeExtendFromBoundary = 0;
