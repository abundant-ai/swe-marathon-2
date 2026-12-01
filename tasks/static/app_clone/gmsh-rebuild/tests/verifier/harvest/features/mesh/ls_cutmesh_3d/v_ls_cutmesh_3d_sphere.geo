SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.5;
Mesh 3;
Levelset Sphere(1) = {{0,0,0}, 0.6};
Levelset CutMesh {1};
Save "v_ls_cutmesh_3d_sphere.msh";
