SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.15;
Levelset Sphere(1) = {{0,0,0}, 0.5};
Mesh 2;
AdaptMesh {1} {1} {{0.05, 0.01, 0.1}} {1, 1};
Save "out.msh";
