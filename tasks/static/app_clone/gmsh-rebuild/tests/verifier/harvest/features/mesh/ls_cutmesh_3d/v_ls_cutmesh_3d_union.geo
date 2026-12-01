SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.5;
Mesh 3;
Levelset Sphere(1) = {{-0.3,0,0}, 0.4};
Levelset Sphere(2) = {{0.3,0,0}, 0.4};
Levelset Union(3) = {1, 2};
Levelset CutMesh {3};
Save "v_ls_cutmesh_3d_union.msh";
