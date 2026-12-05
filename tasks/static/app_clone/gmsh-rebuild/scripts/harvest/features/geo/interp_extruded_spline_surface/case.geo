
lc = 0.15;
Point(1) = {0, 0, 0, lc}; Point(2) = {0.5, 0.3, 0, lc}; Point(3) = {1, 0, 0, lc};
Spline(1) = {1, 2, 3};
a[] = Extrude {0, 0, 1} { Curve{1}; };
b[] = Extrude {{1, 0, 0}, {0, -1, 0}, Pi/3} { Curve{1}; };
c[] = Extrude {{0, 0, 1}, {1, 0, 0}, {0, 0, 0}, Pi/2} { Curve{1}; };
Printf("%g %g %g", a[1], b[1], c[1]);
