SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeFromParametricPoints = 1;
Mesh.MeshSizeMax = 0.2;
