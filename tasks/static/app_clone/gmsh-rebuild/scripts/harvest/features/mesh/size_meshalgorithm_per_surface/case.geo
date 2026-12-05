SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
Disk(3) = {1.4,0.5,0, 0.25, 0.15};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Mesh.MeshSizeMax = 0.1;
Rectangle(10) = {0,1.2,0, 2,1};
MeshAlgorithm Surface{1} = 1;
MeshAlgorithm Surface{10} = 8;
Recombine Surface{10};
