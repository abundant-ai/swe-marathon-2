SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
Disk(3) = {1.4,0.5,0, 0.25, 0.15};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Mesh.MeshSizeMax = 0.1;
View "size" {
ST(0,0,0, 2,0,0, 2,1,0){0.02,0.1,0.1};
ST(0,0,0, 2,1,0, 0,1,0){0.02,0.1,0.03};
};
Background Mesh View[0];
Mesh.Algorithm = 7;
