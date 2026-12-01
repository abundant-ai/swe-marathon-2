SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
f() = Abs(Boundary{Surface{1};});
Fillet{1}{f(0)}{0.2}
Mesh.MeshSizeMax = 0.3;
Mesh.Algorithm = 11;
Mesh.QuadqsSizemapMethod = 1;
Mesh.QuadqsTopologyOptimizationMethods = 100;
