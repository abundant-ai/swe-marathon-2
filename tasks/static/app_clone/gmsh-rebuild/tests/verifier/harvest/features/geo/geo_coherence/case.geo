
Geometry.AutoCoherence = 0;
lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Point(5) = {1, 0, 0, lc}; Point(6) = {2, 0, 0, lc}; Point(7) = {2, 1, 0, lc}; Point(8) = {1, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Line(5) = {5, 6}; Line(6) = {6, 7}; Line(7) = {7, 8}; Line(8) = {8, 5};
Line(9) = {3, 2};
Spline(10) = {1, 3};
Spline(11) = {1, 3};
Circle(12) = {4, 1, 2};
Circle(13) = {4, 1, 2};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Curve Loop(2) = {5:8}; Plane Surface(2) = {2};
cnt_Point[] = Point{:}; cnt_Curve[] = Curve{:};
Printf("before: p=%g c=%g", #cnt_Point[], #cnt_Curve[]);
Coherence;
cnt_Point[] = Point{:}; cnt_Curve[] = Curve{:};
Printf("after: p=%g c=%g", #cnt_Point[], #cnt_Curve[]);
