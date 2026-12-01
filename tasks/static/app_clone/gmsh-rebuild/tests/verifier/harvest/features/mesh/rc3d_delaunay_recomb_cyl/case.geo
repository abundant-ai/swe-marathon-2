SetFactory("OpenCASCADE");
Cylinder(1) = {0,0,0, 0,0,1, 0.5};
Mesh.MeshSizeMax = 0.25;
Mesh.Recombine3DAll = 1;
Mesh.Recombine3DLevel = 2;
