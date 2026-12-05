SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset Ellipsoid(1) = {{0,0,0}, {1,0,0}, 0.7, 0.4, 0.5};
Levelset CutMesh {1};
Save "v_ls_cutmesh_2d_ellipsoid.msh";
