SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Box(2) = {1,0,0, 1,1,1};
Coherence;
Mesh.MeshSizeMax = 0.3;
Recursive Hide{Volume{2};}
Mesh.MeshOnlyVisible = 1;
