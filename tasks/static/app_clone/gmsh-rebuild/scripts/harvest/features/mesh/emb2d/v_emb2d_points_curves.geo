SetFactory("OpenCASCADE");
Rectangle(1) = {0,0,0, 2,1};
Disk(2) = {0.6,0.5,0, 0.2};
Disk(3) = {1.4,0.5,0, 0.25, 0.15};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Mesh.MeshSizeMax = 0.1;
Point(100) = {1,0.15,0, 0.01};
Point(101) = {0.2,0.2,0, 0.03}; Point(102) = {0.3,0.8,0, 0.03};
Line(100) = {101,102};
Point{100} In Surface{1};
Curve{100} In Surface{1};
