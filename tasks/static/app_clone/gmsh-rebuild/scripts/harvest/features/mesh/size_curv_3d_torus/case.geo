SetFactory("OpenCASCADE");
Torus(1) = {0,0,0, 1, 0.3};
Mesh.MeshSizeFromCurvature = 12;
Mesh.MeshSizeMax = 0.4;
Mesh.MinimumElementsPerTwoPi = 12;
