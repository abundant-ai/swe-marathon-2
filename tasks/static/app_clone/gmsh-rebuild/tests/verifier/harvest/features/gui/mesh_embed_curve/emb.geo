// a square with an interior point and curve to embed
lc = 0.2;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};
Point(10) = {0.7, 0.7, 0, 0.02};
Point(11) = {0.2, 0.3, 0, lc}; Point(12) = {0.5, 0.3, 0, lc};
Line(10) = {11, 12};
