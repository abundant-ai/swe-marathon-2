SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
Field[1] = AutomaticMeshSizeField; Field[1].hMin = 0.05; Field[1].hMax = 0.3;
Background Field = 1;
