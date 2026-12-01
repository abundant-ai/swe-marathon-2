SetFactory("OpenCASCADE");
Rectangle(1) = {-1,-1,0, 2,2};
Mesh.MeshSizeMax = 0.25;
Mesh 2;
Levelset Plane(1) = {1, 2};
Levelset Union(2) = {7, 8};
Levelset CutMesh {42};
Levelset NoSuchThing(3) = {1};
Levelset Sphere(4) = {{0,0,0}, 1, 2};
