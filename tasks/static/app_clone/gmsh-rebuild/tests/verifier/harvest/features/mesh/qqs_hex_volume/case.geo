SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeMax = 0.3;
Mesh.Algorithm = 11;
Mesh.QuadqsTopologyOptimizationMethods = 100;
Mesh.Recombine3DAll = 1;
