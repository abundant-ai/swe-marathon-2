// two overlapping OCC solids
SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Sphere(2) = {1, 1, 1, 0.5};
Mesh.MeshSizeMax = 0.25;
