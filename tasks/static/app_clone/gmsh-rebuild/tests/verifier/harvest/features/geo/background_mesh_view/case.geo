lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};

View "bg" {
  ST(0,0,0, 1,0,0, 1,1,0){0.05, 0.2, 0.2};
  ST(0,0,0, 1,1,0, 0,1,0){0.05, 0.2, 0.2};
};
Background Mesh View[0];
Background Mesh View[4];
