SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Mesh.MeshSizeMax = 0.2;
Compound Surface{3, 8};
Compound Surface{5, 10};
Mesh.CompoundClassify = 1;
