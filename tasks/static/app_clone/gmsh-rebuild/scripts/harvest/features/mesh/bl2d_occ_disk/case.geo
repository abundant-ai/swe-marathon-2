SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Disk(2) = {0,0,0, 0.3};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 0.15;
Field[1] = BoundaryLayer; Field[1].CurvesList = {5}; Field[1].Size = 0.005; Field[1].Thickness = 0.05; Field[1].Ratio = 1.3; Field[1].Quads = 1;
BoundaryLayer Field = 1;
