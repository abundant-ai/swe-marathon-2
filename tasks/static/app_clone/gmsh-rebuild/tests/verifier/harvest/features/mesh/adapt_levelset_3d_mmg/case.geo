SetFactory("OpenCASCADE");
Box(1) = {-1,-1,-1, 2,2,2};
Mesh.MeshSizeMax = 0.4;
Levelset MathEval(1) = "x^2 + y^2 + z^2 - 0.36";
Mesh 3;
AdaptMesh {1} {1} {{0.1, 0.05, 0.4}} {1, 0};
Save "out.msh";
