lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};

a[] = Extrude {0, 0, 1} { Surface{1}; Layers{3}; };
b[] = Extrude {0, 0, 1} { Surface{a[0]}; Layers{ {2, 3}, {0.4, 1} }; Recombine; };
c[] = Extrude {0, 0, 1} { Surface{b[0]}; Layers{ {1, 1, 2}, {0.2, 0.5, 1} }; Recombine; };
d[] = Extrude {0, 0, 0.5} { Surface{c[0]}; Layers{2}; Recombine 1; };
Printf("vols %g %g %g %g", a[1], b[1], c[1], d[1]);
