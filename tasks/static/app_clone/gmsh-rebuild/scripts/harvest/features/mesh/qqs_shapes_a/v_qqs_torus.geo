SetFactory("OpenCASCADE");
Torus(1) = {0,0,0, 1, 0.3};
Mesh.MeshSizeMax = 0.4;
Mesh.Algorithm = 11;
Mesh.QuadqsTopologyOptimizationMethods = 100;
