Merge "box.stl";
ClassifySurfaces{30*Pi/180, 1, 1, 30*Pi/180};
CreateGeometry;
Surface Loop(1) = Surface{:};
Volume(1) = {1};
Mesh.MeshSizeMax = 0.2;
Mesh.Algorithm = 8;
Mesh.RecombineAll = 1;
