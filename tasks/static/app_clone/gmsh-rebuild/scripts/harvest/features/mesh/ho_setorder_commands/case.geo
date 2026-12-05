SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Mesh 3;
SetOrder 2;
Save "o2.msh";
OptimizeMesh "HighOrderElastic";
Save "o2_elastic.msh";
SetOrder 3;
OptimizeMesh "HighOrder";
Save "o3_opt.msh";
