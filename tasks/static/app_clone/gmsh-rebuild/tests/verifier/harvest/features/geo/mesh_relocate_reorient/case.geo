
lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
Mesh 3;
Translate {0.1, 0, 0} { Point{1}; }
RelocateMesh Point {1};
RelocateMesh Curve {:};
RelocateMesh Surface {1};
ReorientMesh Volume {e[1]};
RenumberMeshNodes;
RenumberMeshElements;
Save "out.msh";
