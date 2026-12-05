
lc = 0.2;
Point(1) = {1, 0, 0, lc}; Point(2) = {2, 0, 0, lc}; Point(3) = {2, 0, 1, lc}; Point(4) = {1, 0, 1, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
a[] = Extrude {{0, 0, 1}, {0, 0, 0}, 2*Pi/3} { Surface{1}; Layers{3}; };
b[] = Extrude {{0, 0, 1}, {0, 0, 0}, 2*Pi/3} { Surface{a[0]}; Layers{3}; };
c[] = Extrude {{0, 0, 1}, {0, 0, 0}, 2*Pi/3} { Surface{b[0]}; Layers{3}; };
Coherence;
Printf("%g %g %g", a[1], b[1], c[1]);
