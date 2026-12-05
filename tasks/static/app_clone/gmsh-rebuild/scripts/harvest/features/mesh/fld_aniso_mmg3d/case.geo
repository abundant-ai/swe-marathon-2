SetFactory("OpenCASCADE");
Box(1) = {0,0,0, 1,1,1};
Mesh.MeshSizeMax = 0.3;
Field[1] = MathEvalAniso; Field[1].M11 = "400"; Field[1].M22 = "25"; Field[1].M33 = "25";
Field[1].M12 = "0"; Field[1].M13 = "0"; Field[1].M23 = "0";
Background Field = 1;
Mesh.Algorithm3D = 7;
Mesh.AnisoMax = 10;
