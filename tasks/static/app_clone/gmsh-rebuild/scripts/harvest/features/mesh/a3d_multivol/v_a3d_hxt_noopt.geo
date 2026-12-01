SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Sphere(3) = {1,0.5,0.5, 0.3};
BooleanFragments{ Volume{1,2,3}; Delete; }{}
Mesh.MeshSizeMax = 0.2;
Mesh.Algorithm3D = 10;
Mesh.Optimize = 0;
