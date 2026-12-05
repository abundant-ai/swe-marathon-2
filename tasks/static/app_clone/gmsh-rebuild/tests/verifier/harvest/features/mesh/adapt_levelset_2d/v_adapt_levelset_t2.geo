SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.15;
Levelset MathEval(1) = "x^2 + y^2 - 0.25";
Mesh 2;
AdaptMesh {2} {1} {{300, 0.01, 0.2}} {2, 0};
Save "v_adapt_levelset_t2.msh";
