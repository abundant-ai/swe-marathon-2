
lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, 0.1}; Point(4) = {0, 1, 0, lc};
Point(5) = {0.5, 1.5, 0, lc};
Line(1) = {1, 2}; Spline(2) = {2, 5, 3}; BSpline(3) = {3, 5, 4}; Bezier(4) = {4, 5, 1};
Point(6) = {3, 0, 0, lc}; Point(7) = {2, 0, 0, lc}; Point(8) = {3, 1, 0, lc};
Circle(5) = {7, 6, 8};
Curve Loop(1) = {1:4}; Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
Transfinite Curve{1} = 5;
Physical Volume(1) = {e[1]};
