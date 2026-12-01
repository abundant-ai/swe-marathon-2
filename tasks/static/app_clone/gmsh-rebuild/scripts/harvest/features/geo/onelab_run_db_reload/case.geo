
DefineConstant[
  n = {2, Min 1, Max 3, Step 1, Name "Params/n", Loop 0, Graph "0200"},
  k = {0.5, Choices {0.5, 0.25}, Name "Params/k", Loop 0},
  r = {1, Name "Params/r", Graph "02"}
];
Printf(StrCat("action [", OnelabAction, Sprintf("] n=%g k=%g", n, k)));
Point(1) = {0, 0, 0, k}; Point(2) = {n, 0, 0, k}; Point(3) = {n, 1, 0, k}; Point(4) = {0, 1, 0, k};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
