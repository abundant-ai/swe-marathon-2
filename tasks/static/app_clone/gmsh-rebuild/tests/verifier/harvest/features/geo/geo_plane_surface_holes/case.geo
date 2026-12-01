
lc = 0.1;
Point(1) = {0, 0, 0, lc}; Point(2) = {2, 0, 0, lc}; Point(3) = {2, 2, 0, lc}; Point(4) = {0, 2, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Point(5) = {0.5, 0.5, 0, lc}; Point(6) = {0.7, 0.5, 0, lc}; Point(7) = {0.3, 0.5, 0, lc};
Circle(5) = {6, 5, 7}; Circle(6) = {7, 5, 6};
Curve Loop(2) = {5, 6};
Point(8) = {1.2, 1.2, 0, lc}; Point(9) = {1.6, 1.2, 0, lc}; Point(10) = {1.6, 1.6, 0, lc};
Line(7) = {8, 9}; Line(8) = {9, 10}; Line(9) = {10, 8};
Curve Loop(3) = {-7, -9, -8};
Plane Surface(1) = {1, 2, 3};
Plane Surface(2) = {2};
Curve Loop(4) = {4, 2, 1, 3};
Plane Surface(3) = {4};
