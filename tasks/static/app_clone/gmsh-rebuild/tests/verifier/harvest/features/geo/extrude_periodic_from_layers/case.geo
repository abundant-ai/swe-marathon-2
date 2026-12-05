lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};

Transfinite Curve{1:4} = 4; Transfinite Surface{1}; Recombine Surface{1};
a[] = Extrude {0, 0, 1} { Surface{1}; Layers{3}; Recombine; };
b[] = Extrude {{0, 0, 1}, {2, 0, 0}, Pi/2} { Surface{a[2]}; Layers{3}; Recombine; };
