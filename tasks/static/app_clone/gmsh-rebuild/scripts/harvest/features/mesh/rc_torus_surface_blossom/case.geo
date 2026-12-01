SetFactory("OpenCASCADE");
Torus(1) = {0,0,0, 1, 0.4};
Mesh.MeshSizeMax = 0.3;
Mesh.RecombineAll = 1;
Mesh.RecombinationAlgorithm = 1;
Mesh.Algorithm = 6;
