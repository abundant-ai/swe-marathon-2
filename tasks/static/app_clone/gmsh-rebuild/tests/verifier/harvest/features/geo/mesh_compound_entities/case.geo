
lc = 0.1;
Point(1) = {0, 0, 0, lc}; Point(2) = {0.5, 0.1, 0, lc}; Point(3) = {1, 0, 0, lc};
Point(4) = {1, 1, 0, lc}; Point(5) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 5}; Line(5) = {5, 1};
Curve Loop(1) = {1:5};
Plane Surface(1) = {1};
Point(6) = {2, 0, 0, lc}; Point(7) = {2, 1, 0, lc};
Line(6) = {3, 6}; Line(7) = {6, 7}; Line(8) = {7, 4};
Curve Loop(2) = {6, 7, 8, -3}; Plane Surface(2) = {2};
Compound Curve {1, 2};
Compound Surface {1, 2};
Compound Curve {7} MeshAlgorithm 1;
