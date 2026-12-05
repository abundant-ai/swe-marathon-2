
Geometry.AutoCoherence = 0;
Point(1) = {0, 0, 0, 0.3}; Point(2) = {1, 0, 0, 0.3}; Point(3) = {1, 1e-12, 0, 0.3}; Point(4) = {1, 1, 0, 0.3};
Point(5) = {0, 1, 0, 0.3};
Line(1) = {1, 2}; Line(2) = {3, 4}; Line(3) = {4, 5}; Line(4) = {5, 1};
Coherence Point{2, 3};
cnt_Point[] = Point{:};
Printf("p=%g", #cnt_Point[]);
Coherence Point{4};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Coherence Mesh;
Coherence Foo;
