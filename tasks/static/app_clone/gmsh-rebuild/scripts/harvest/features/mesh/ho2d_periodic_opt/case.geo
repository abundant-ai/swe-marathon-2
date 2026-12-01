SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 1,1};
Disk(2) = {0.5,0.5,0, 0.25};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 0.15;
Periodic Curve{8} = {7} Translate{1,0,0};
Mesh.ElementOrder = 3;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderPeriodic = 1;
Mesh.HighOrderThresholdMin = 0.9;
