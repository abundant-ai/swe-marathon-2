lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};

Physical Curve("Wall") = {1, 2};
Physical Surface("Fluid") = {1};
Physical Point("P1") = {1};
For i In {1:3}
  Physical Curve(Sprintf("c%g", i)) = {i};
EndFor
Printf(Curve{1});
Printf(StrCat("[", Surface{1}, "]"));
Printf(Physical Curve{1});
Printf(Physical Surface{2});
