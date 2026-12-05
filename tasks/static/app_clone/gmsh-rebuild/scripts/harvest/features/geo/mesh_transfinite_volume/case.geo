
lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
Transfinite Curve {:} = 4;
Transfinite Surface {:};
Recombine Surface {:};
Transfinite Volume {e[1]} = {1, 2, 3, 4, 5, 6, 10, 14};
Transfinite Volume {e[1]} = {1, 2};
Transfinite Volume {:};
TransfQuadTri {e[1]};
TransfQuadTri {:};
