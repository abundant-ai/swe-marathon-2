
Point(1) = {0, 0, 0, 1}; Point(2) = {1, 0.5, 0, 1}; Point(3) = {2, -0.5, 0, 1}; Point(4) = {3, 0, 0, 1};
Point(5) = {3, 2, 0, 1}; Point(6) = {1.5, 2.5, 0, 1}; Point(7) = {0, 2, 0, 1};
Point(8) = {1.5, 1, 0, 1}; Point(9) = {1.7, 1, 0, 1};
Spline(1) = {1, 2, 3, 4};
BSpline(2) = {4, 5, 6};
Bezier(3) = {6, 7, 1};
Curve Loop(1) = {1, 2, 3};
Plane Surface(1) = {1};
Mesh.MeshSizeFromCurvature = 6;
Mesh.MeshSizeMax = 0.5;
Mesh.MeshSizeExtendFromBoundary = 0;
