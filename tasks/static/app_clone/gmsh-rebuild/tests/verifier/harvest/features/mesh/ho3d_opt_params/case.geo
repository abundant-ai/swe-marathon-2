SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Mesh.ElementOrder = 2;
Mesh.HighOrderOptimize = 2;
Mesh.HighOrderNumLayers = 3;
Mesh.HighOrderPassMax = 3;
Mesh.HighOrderIterMax = 50;
Mesh.HighOrderThresholdMin = 0.5;
Mesh.HighOrderThresholdMax = 1.5;
Mesh.HighOrderPoissonRatio = 0.4;
