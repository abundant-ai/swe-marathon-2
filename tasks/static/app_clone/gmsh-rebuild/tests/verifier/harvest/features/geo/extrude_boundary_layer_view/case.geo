
View "bl" {
  SP(0, 0, 0){0.2}; SP(1, 0, 0){0.1}; SP(1, 1, 0){0.2}; SP(0, 1, 0){0.1};
};
lc = 0.2;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Mesh 2;
e[] = Extrude { Surface{1}; Layers{2, 1}; Using View[0]; };
Printf("%g", #e[]);
Save "bl.msh";
