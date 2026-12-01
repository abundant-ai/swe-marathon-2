SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
Field[1] = MathEval; Field[1].F = "0.05 + 0.3*(x+y+z)/3";
Background Field = 1;
Mesh.Algorithm3D = 4;
