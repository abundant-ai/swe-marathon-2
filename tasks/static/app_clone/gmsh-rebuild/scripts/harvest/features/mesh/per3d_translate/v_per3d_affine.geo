SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.25;
Periodic Surface{2} = {1} Affine{1,0,0,1, 0,1,0,0, 0,0,1,0, 0,0,0,1};
