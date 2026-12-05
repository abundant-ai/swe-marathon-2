
Geometry.AutoCoherence = 2;
Geometry.Tolerance = 1e-3;
Point(1) = {0, 0, 0, 0.3}; Point(2) = {1, 0, 0, 0.3}; Point(3) = {1.0001, 1, 0, 0.3}; Point(4) = {0, 1, 0, 0.3};
Point(5) = {1, 0.00001, 0, 0.3}; Point(6) = {1, 1, 0, 0.3};
Line(1) = {1, 2}; Line(2) = {5, 3}; Line(3) = {6, 4}; Line(4) = {4, 1};
Line(5) = {2, 1};
Coherence;
cnt_Point[] = Point{:}; cnt_Curve[] = Curve{:};
Printf("p=%g c=%g", #cnt_Point[], #cnt_Curve[]);
