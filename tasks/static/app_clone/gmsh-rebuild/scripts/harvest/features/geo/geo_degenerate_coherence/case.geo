
Geometry.AutoCoherence = 0;
Point(1) = {0, 0, 0, 0.3}; Point(2) = {1, 0, 0, 0.3}; Point(3) = {1, 0, 0, 0.3}; Point(4) = {0, 1, 0, 0.3};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
Coherence;
cnt_Point[] = Point{:}; cnt_Curve[] = Curve{:}; cnt_Surface[] = Surface{:}; cnt_Volume[] = Volume{:};
Printf("p=%g c=%g s=%g v=%g", #cnt_Point[], #cnt_Curve[], #cnt_Surface[], #cnt_Volume[]);
