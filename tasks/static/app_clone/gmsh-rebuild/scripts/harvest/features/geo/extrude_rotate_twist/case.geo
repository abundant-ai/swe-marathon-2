lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};

a[] = Extrude {{0, 1, 0}, {-1, 0, 0}, Pi/2} { Surface{1}; Layers{4}; Recombine; };
b[] = Extrude {{0, 0, 2}, {0, 0, 1}, {0.5, 0.5, 0}, Pi/4} { Surface{a[0]}; Layers{3}; };
c[] = Extrude {{1, 0, 0}, {0, -2, 0}, Pi/2} { Curve{1}; };
Printf("%g %g %g", a[1], b[1], #c[]);
