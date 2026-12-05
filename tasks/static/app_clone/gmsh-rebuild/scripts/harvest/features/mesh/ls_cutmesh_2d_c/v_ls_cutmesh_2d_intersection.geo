SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset Sphere(1) = {{-0.2,0,0}, 0.5};
Levelset Sphere(2) = {{0.2,0,0}, 0.5};
Levelset Intersection(3) = {1, 2};
Levelset CutMesh {3};
Save "v_ls_cutmesh_2d_intersection.msh";
