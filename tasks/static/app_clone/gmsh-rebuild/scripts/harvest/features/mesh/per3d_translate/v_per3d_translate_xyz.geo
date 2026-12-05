SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.25;
Periodic Surface{2} = {1} Translate{1,0,0};
Periodic Surface{4} = {3} Translate{0,1,0};
Periodic Surface{6} = {5} Translate{0,0,1};
