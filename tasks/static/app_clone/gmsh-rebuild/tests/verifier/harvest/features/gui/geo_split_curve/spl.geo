// a spline through five points, to be split in the GUI
lc = 0.1;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Point(5) = {0.5, 0.5, 0, lc}; Point(6) = {0.25, 0.75, 0, lc}; Point(7) = {0.75, 0.25, 0, lc};
Spline(1) = {4, 6, 5, 7, 2};
Line(2) = {2, 3}; Line(3) = {3, 4};
