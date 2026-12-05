SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
Disk(3) = {1.4,0.5,0, 0.25, 0.15};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Mesh.MeshSizeMax = 0.1;
Mesh.ElementOrder = 3;
Mesh.HighOrderOptimize = 1;
Mesh.HighOrderDistCAD = 1;
Mesh.HighOrderThresholdMin = 0.9;
