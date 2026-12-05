SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Mesh.MeshSizeMax = 0.5;
Mesh.ElementOrder = 3;
Mesh.HighOrderOptimize = 1;
Mesh.HighOrderPrimSurfMesh = 1;
Mesh.HighOrderThresholdMin = 0.9;
