SetFactory("OpenCASCADE");
General.Terminal = 1;
Disk(1)={0,0,0,1};
Disk(2)={0,0,0,0.4};
BooleanDifference{Surface{1};Delete;}{Surface{2};Delete;}
Mesh.MeshSizeMax=0.3;
Extrude{0,0,1}{Surface{1};Layers{3};}
Physical Volume(1)={1};
Homology;
Cohomology({1}){{1},{}};
