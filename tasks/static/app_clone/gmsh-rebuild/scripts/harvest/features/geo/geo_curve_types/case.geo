
lc = 0.2;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc};
Point(4) = {0, 1, 0, lc}; Point(5) = {0.5, 1.5, 0, lc}; Point(6) = {2, 0.5, 0, lc};
Point(7) = {3, 0, 0, lc}; Point(8) = {2.5, 0, 0, lc}; Point(9) = {2.5, 0.5, 0, lc};
Point(10) = {2.5, 0.25, 0, lc}; Point(11) = {2.5, -0.5, 0, lc};
Line(1) = {1, 2};
Spline(2) = {2, 6, 3};
BSpline(3) = {3, 5, 4};
Bezier(4) = {4, 5, 1};
Circle(5) = {7, 8, 9};
Ellipse(6) = {7, 8, 7, 10};
Circle(7) = {11, 8, 7};
Nurbs(8) = {1, 4, 5, 3, 2} Knots {0, 0, 0, 0.4, 0.6, 1, 1, 1} Order 2;
Line(9) = {1, 5, 3};
Curve(10) = {2, 7};
cnt_Curve[] = Curve{:};
Printf("curves %g", #cnt_Curve[]);
