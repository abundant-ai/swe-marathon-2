SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.4;
Torus(1) = {0,0,0,1,0.4};
Physical Volume(1) = {1};
Physical Surface(2) = {1};
Homology({1}){{2},{}};
