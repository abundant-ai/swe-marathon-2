SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset Quadric(1) = {{0,0,0}, {1,0,0}, 1, 1, 0, 0, -0.3};
Levelset CutMesh {1};
Save "v_ls_cutmesh_2d_quadric.msh";
