
Macro MakeBox
  p1 = newp; Point(p1) = {x0, y0, 0, 0.5};
  p2 = newp; Point(p2) = {x0 + 1, y0, 0, 0.5};
  p3 = newp; Point(p3) = {x0 + 1, y0 + 1, 0, 0.5};
  p4 = newp; Point(p4) = {x0, y0 + 1, 0, 0.5};
  l1 = newc; Line(l1) = {p1, p2};
  l2 = newc; Line(l2) = {p2, p3};
  l3 = newc; Line(l3) = {p3, p4};
  l4 = newc; Line(l4) = {p4, p1};
  ll = newcl; Curve Loop(ll) = {l1, l2, l3, l4};
  s = news; Plane Surface(s) = {ll};
  surfs[] += s;
Return
surfs[] = {};
For i In {0:2}
  x0 = 2 * i; y0 = i;
  Call MakeBox;
EndFor
Printf("%g surfaces, newreg=%g newll=%g newsl=%g newv=%g newf=%g", #surfs[], newreg, newll, newsl, newv, newf);
Physical Surface("boxes") = surfs[];
