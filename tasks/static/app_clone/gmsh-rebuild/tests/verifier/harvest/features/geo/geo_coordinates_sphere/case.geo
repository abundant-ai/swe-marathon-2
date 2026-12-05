
lc = 0.1;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Sphere(1) = {1, 2};
Coordinates Surface 1;
Point(3) = {0.1, 0.2, 0, lc}; Point(4) = {0.5, 0.2, 0, lc}; Point(5) = {0.5, 0.6, 0, lc};
Euclidian Coordinates;
Point(6) = {3, 3, 3, lc};
PolarSphere(2) = {1, 2};
Coordinates Surface 2;
Point(7) = {0.3, 0.3, 0, lc};
Euclidian Coordinates;
PolarSphere(3) = {1};
Coordinates Surface 99;
cnt_Point[] = Point{:};
Printf("pts %g", #cnt_Point[]);
For i In {3:7}
  xyz[] = Point{i};
  Printf("p%g %.6f %.6f %.6f", i, xyz[0], xyz[1], xyz[2]);
EndFor
