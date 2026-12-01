
lc = 0.15;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0.2, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0.3, lc};
Line(1) = {1, 2}; pm = newp; Point(pm) = {1.1, 0.5, 0.1, lc}; Spline(2) = {2, pm, 3};
Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Surface(1) = {1};
Point(10) = {3, 0, 0, lc}; Point(11) = {4, 0, 0, lc}; Point(12) = {3.5, 1, 0.5, lc};
Line(10) = {10, 11}; Line(11) = {11, 12}; Line(12) = {12, 10};
Curve Loop(2) = {10, 11, 12};
Surface(2) = {2};
Ruled Surface(3) = {2};
Line(13) = {1, 3};
Curve Loop(4) = {1, 13, -10};
Surface(5) = {4};
