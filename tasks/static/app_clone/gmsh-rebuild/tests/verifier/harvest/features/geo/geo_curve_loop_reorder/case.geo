
Point(1) = {0, 0, 0, 0.3}; Point(2) = {1, 0, 0, 0.3}; Point(3) = {1, 1, 0, 0.3}; Point(4) = {0, 1, 0, 0.3};
Line(1) = {1, 2}; Line(2) = {3, 2}; Line(3) = {3, 4}; Line(4) = {1, 4};
Curve Loop(1) = {1, -2, 3, -4};
Plane Surface(1) = {1};
Curve Loop(2) = {1, 2, 3, 4};
Plane Surface(2) = {2};
Curve Loop(3) = {4, 3, 2, 1};
Curve Loop(4) = {1, 3};
