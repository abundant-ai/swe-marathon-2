SetFactory("OpenCASCADE");
Sphere(1) = {0,0,0, 1};
Mesh.MeshSizeMax = 0.6;
Mesh 3;
SetOrder 2;
RefineMesh;
Save "out.msh";
