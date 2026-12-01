SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.5;
Mesh 3;
Levelset MathEval(1) = "x^2 + 2*y^2 - 0.4";
Levelset CutMesh {1};
Save "v_ls_cutmesh_3d_matheval.msh";
