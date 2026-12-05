SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset MathEval(1) = "x^2 + 2*y^2 - 0.4";
Levelset SplitMesh {1};
Save "v_ls_splitmesh_2d.msh";
