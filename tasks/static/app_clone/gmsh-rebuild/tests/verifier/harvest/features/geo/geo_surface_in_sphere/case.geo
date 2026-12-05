
lc = 0.2;
Point(1) = {0, 0, 0, lc};
Point(2) = {1, 0, 0, lc}; Point(3) = {0, 1, 0, lc}; Point(4) = {0, 0, 1, lc};
Circle(1) = {2, 1, 3}; Circle(2) = {3, 1, 4}; Circle(3) = {4, 1, 2};
Curve Loop(1) = {1, 2, 3};
Surface(1) = {1} In Sphere {1};
Surface(2) = {1} In Sphere {99};
Surface(3) = {1} Using Point {1};
