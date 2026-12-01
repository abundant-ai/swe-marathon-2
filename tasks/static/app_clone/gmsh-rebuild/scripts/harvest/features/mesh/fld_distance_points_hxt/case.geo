SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Field[1] = Distance; Field[1].PointsList = {1, 2};
Field[2] = MathEval; Field[2].F = "0.03 + 0.4*F1";
Background Field = 2;
Mesh.Algorithm3D = 10;
