
Printf("%g %g %g %g %g %g %g %g", newp, newl, newc, newll, newcl, news, newsl, newv);
Point(5) = {0, 0, 0}; Point(newp) = {1, 0, 0}; Line(newl) = {5, 6};
Printf("%g %g %g", newp, newl, newreg);
Geometry.OldNewReg = 0;
Printf("%g", newreg);
Geometry.OldNewReg = 1;
Printf("%g", newreg);
SetMaxTag Point(1000);
Printf("after setmaxtag %g", newp);
SetMaxTag Curve(50);
Printf("%g", newc);
SetTag Point(5, 77);
cnt_Point[] = Point{:};
Printf("%g", #cnt_Point[]);
pts[] = Point{:};
Printf("%g %g", pts[]);
Field[1] = MathEval; Field[1].F = "1";
Printf("newf %g", newf);
