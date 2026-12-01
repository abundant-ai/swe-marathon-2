SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Sphere(2) = {0.5,0.5,0.5, 0.3};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Periodic Surface{13} = {8} Translate{1,0,0};
Mesh.ElementOrder = 2;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderPeriodic = 2;
Mesh.HighOrderSavePeriodic = 1;
