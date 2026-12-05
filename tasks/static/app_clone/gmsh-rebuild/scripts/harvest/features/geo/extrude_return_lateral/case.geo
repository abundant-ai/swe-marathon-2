lc = 0.5;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};

Geometry.ExtrudeReturnLateralEntities = 0;
a[] = Extrude {0, 0, 1} { Surface{1}; };
Printf("no lateral: %g", #a[]);
Geometry.ExtrudeReturnLateralEntities = 1;
b[] = Extrude {0, 0, 1} { Surface{a[0]}; };
Printf("lateral: %g", #b[]);
Geometry.ExtrudeReturnLateralEntities = 0;
c[] = Extrude {1, 0, 0} { Curve{2}; };
Printf("curve no lateral: %g", #c[]);
