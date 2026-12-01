SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Mesh.MeshSizeMax = 0.6;
Mesh.Algorithm = 11;
Mesh.QuadqsTopologyOptimizationMethods = 100;
