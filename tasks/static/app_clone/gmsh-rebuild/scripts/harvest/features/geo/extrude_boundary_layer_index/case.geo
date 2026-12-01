
lc = 0.15;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e1[] = Extrude { Curve{1}; Layers{3, 0.1}; Using Index[0]; };
e2[] = Extrude { Curve{3}; Layers{ {2, 2}, {0.05, 0.1} }; Using Index[1]; Recombine; ScaleLastLayer; };
e3[] = Extrude { Curve{2}; Layers{2, -0.1}; Using Index[0]; Using View[3]; };
Printf("%g %g %g", #e1[], #e2[], #e3[]);
