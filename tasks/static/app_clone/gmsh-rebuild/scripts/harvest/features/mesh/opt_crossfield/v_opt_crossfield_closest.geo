SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeMax = 0.35;
Mesh.CrossFieldClosestPoint = 1;
Mesh.Algorithm = 8;
Mesh.RecombineAll = 1;
