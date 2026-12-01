SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 1, Pi/3};
Mesh.MeshSizeMax = 0.2;
Periodic Surface{5} = {4} Rotate{{0,0,1},{0,0,0},Pi/3};
