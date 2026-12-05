SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh.RecombineAll = 1;
Mesh 2;
Levelset Sphere(1) = {{0,0,0}, 0.6};
Levelset CutMesh {1};
Save "v_ls_cutmesh_quads.msh";
