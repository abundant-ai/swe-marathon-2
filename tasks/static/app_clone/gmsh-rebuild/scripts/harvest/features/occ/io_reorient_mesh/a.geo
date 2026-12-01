SetFactory("OpenCASCADE");
General.Terminal = 1;
Box(1) = {0,0,0,1,1,1}; Sphere(2) = {0.5,0.5,0.5,0.2};
BooleanFragments{Volume{1};Delete;}{Volume{2};Delete;}
ReorientMesh Volume{1,2};
Mesh.MeshSizeMax=0.3;
