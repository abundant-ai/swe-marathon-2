lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};

Recombine Surface{1};
Transfinite Curve{1:4} = 3;
Transfinite Surface{1};
a[] = Extrude {0, 0, 1} { Surface{1}; Layers{2}; Recombine; QuadTriAddVerts; };
b[] = Extrude {0, 0, 1} { Surface{a[0]}; Layers{2}; Recombine; QuadTriNoNewVerts; };
c[] = Extrude {0, 0, 1} { Surface{b[0]}; Layers{2}; Recombine; QuadTriAddVerts RecombLaterals; };
d[] = Extrude {0, 0, 1} { Surface{c[0]}; Layers{2}; Recombine; QuadTriNoNewVerts RecombLaterals; };
