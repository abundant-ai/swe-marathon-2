SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset Plane(1) = {0, 1, 0, 0};
Levelset Plane(2) = {1, 0, 0, -0.2};
Levelset Crack(3) = {1, 2};
Levelset CutMesh {3};
Save "v_ls_cutmesh_2d_crack.msh";
