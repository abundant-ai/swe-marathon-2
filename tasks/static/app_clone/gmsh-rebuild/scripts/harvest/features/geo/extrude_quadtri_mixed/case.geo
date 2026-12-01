
lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Point(5) = {2, 0, 0, lc}; Point(6) = {2, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Line(5) = {2, 5}; Line(6) = {5, 6}; Line(7) = {6, 3};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Curve Loop(2) = {5, 6, 7, -2}; Plane Surface(2) = {2};
Transfinite Curve{:} = 3; Transfinite Surface{1, 2};
Recombine Surface{2};
v1[] = Extrude {0, 0, 1} { Surface{1}; Layers{3}; Recombine; };
v2[] = Extrude {0, 0, 1} { Surface{2}; Layers{3}; Recombine; QuadTriNoNewVerts; };
