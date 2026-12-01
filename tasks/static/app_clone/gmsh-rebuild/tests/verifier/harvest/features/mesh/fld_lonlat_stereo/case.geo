SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Field[1] = MathEval; Field[1].F = "0.1 + 0.2*Abs(y)";
Field[2] = LonLat; Field[2].InField = 1;
Background Field = 2;
Mesh.MeshSizeMax = 0.4;
