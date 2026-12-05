
lc = 0.15;
Point(1) = {0, 0, 0, lc};
Point(2) = {1, 0, 0, lc}; Point(3) = {0, 1, 0, lc}; Point(4) = {0, 0, 1, lc}; Point(5) = {-1, 0, 0, lc};
Point(6) = {0, -1, 0, lc}; Point(7) = {0, 0, -1, lc};
Circle(1) = {2, 1, 3}; Circle(2) = {3, 1, 5}; Circle(3) = {5, 1, 6}; Circle(4) = {6, 1, 2};
Circle(5) = {2, 1, 7}; Circle(6) = {7, 1, 5}; Circle(7) = {5, 1, 4}; Circle(8) = {4, 1, 2};
Circle(9) = {6, 1, 7}; Circle(10) = {7, 1, 3}; Circle(11) = {3, 1, 4}; Circle(12) = {4, 1, 6};
Curve Loop(1) = {1, 11, 8}; Surface(1) = {1};
Curve Loop(2) = {2, 7, -11}; Surface(2) = {2};
Curve Loop(3) = {3, -12, -7}; Surface(3) = {3};
Curve Loop(4) = {4, -8, 12}; Surface(4) = {4};
Curve Loop(5) = {-10, -5, 1}; Surface(5) = {5} In Sphere {1};
Curve Loop(6) = {-2, -10, 6}; Surface(6) = {6};
Curve Loop(7) = {-6, -9, -3}; Surface(7) = {7};
Curve Loop(8) = {9, -5, -4}; Surface(8) = {8};
Surface Loop(1) = {1:8};
Volume(1) = {1};
