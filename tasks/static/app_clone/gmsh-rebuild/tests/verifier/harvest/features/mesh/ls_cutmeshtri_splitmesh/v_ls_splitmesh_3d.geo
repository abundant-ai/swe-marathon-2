SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.5;
Mesh 3;
Levelset Plane(1) = {1, 0.5, 0, -0.1};
Levelset SplitMesh {1};
Save "v_ls_splitmesh_3d.msh";
