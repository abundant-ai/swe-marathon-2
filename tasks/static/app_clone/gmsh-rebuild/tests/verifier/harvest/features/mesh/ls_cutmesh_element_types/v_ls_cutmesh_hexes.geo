SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Transfinite Curve{:} = 5; Transfinite Surface{:}; Recombine Surface{:};
Transfinite Volume{1}; Recombine Volume{1};
Mesh 3;
Levelset Sphere(1) = {{0,0,0}, 0.6};
Levelset CutMesh {1};
Save "v_ls_cutmesh_hexes.msh";
