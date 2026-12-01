SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 2,1,0.5};
Cylinder(2) = {1,0.5,-0.1, 0,0,0.7, 0.25};
BooleanDifference{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Mesh.Optimize = 0;
Mesh 3;
OptimizeMesh "MesquiteImprove3D";
Save "v_opt_cmd_mesquiteimprove3d.msh";
