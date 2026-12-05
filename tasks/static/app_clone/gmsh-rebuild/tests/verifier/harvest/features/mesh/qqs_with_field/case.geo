SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 0.1;
Field[1] = MathEval; Field[1].F = "0.1 + 0.1*x";
Background Field = 1;
Mesh.Algorithm = 11;
Mesh.QuadqsSizemapMethod = 3;
