SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.15;
Levelset MathEval(1) = "x^2 + y^2 - 0.25";
Mesh 2;
AdaptMesh {4} {1} {{0.05, 0.005, 0.1, 15, 0.03}} {2, 0};
Save "v_adapt_levelset_t4.msh";
