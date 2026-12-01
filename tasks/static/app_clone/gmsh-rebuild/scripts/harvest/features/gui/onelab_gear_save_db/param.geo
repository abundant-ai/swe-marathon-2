// ONELAB parameters of several kinds, edited from the GUI tree
DefineConstant[ n = {4, Min 2, Max 10, Step 1, Name "Parameters/1Number of divisions"} ];
DefineConstant[ r = {0.3, Min 0.1, Max 0.45, Step 0.05, Name "Parameters/2Hole radius"} ];
DefineConstant[ quad = {0, Choices{0, 1}, Name "Parameters/3Recombine"} ];
DefineConstant[ alg = {6, Choices{1 = "MeshAdapt", 5 = "Delaunay", 6 = "Frontal"}, Name "Parameters/4Algorithm"} ];
DefineConstant[ lbl = {"plate", Name "Parameters/5Label"} ];
SetFactory("OpenCASCADE");
Rectangle(1) = {0, 0, 0, 1, 1};
Disk(2) = {0.5, 0.5, 0, r};
BooleanDifference{ Surface{1}; Delete; }{ Surface{2}; Delete; }
Mesh.MeshSizeMax = 1 / n;
Mesh.Algorithm = alg;
Mesh.RecombineAll = quad;
Physical Surface(Str(lbl)) = {1};
