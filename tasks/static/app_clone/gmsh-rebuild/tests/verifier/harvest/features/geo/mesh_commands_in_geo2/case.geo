lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};

Mesh 2;
RecombineMesh;
Save "rec.msh";
OptimizeMesh "Laplace2D";
PartitionMesh 2;
Save "part.msh";
TransformMesh {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
Save "tr.msh";
