SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
Mesh.MeshSizeMax = 0.4;
Mesh.Algorithm3D = 9;
Recombine Volume{1};
