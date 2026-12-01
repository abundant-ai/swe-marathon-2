
lc = 0.2;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc};
Circle(1) = {1, 2, 3};
Geometry.ExtrudeSplinePoints = 3;
a[] = Extrude {{0, 1, 0}, {0, 0, 0}, Pi/2} { Curve{1}; };
Geometry.ExtrudeSplinePoints = 10;
b[] = Extrude {{0, 1, 0}, {0, 0, 0}, -Pi/2} { Curve{1}; };
Printf("%g %g", a[1], b[1]);
