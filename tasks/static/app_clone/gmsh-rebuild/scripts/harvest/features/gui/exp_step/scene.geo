// small OCC model with physical groups, meshed in the session
SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 0.5};
Cylinder(2) = {0.5, 0.5, 0.5, 0, 0, 0.4, 0.25};
BooleanUnion{ Volume{1}; Delete; }{ Volume{2}; Delete; }
Mesh.MeshSizeMax = 0.3;
Physical Volume("solid", 10) = {1};
Physical Surface("skin", 20) = Surface{:};
