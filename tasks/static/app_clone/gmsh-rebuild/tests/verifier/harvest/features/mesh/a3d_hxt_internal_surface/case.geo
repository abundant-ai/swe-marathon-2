SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Rectangle(10) = {0.2,0.2,0.5, 0.6,0.6};
BooleanFragments{ Volume{1}; Delete; }{ Surface{10}; Delete; }
Mesh.MeshSizeMax = 0.2;
Mesh.Algorithm3D = 10;
