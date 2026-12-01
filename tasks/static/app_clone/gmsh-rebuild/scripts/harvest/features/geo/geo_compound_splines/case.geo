
Point(1) = {0, 0, 0, 0.1}; Point(2) = {1, 0.3, 0, 0.1}; Point(3) = {2, -0.2, 0, 0.1}; Point(4) = {3, 0, 0, 0.1};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4};
Compound Spline(10) = {1, 2, 3} Using 5;
Compound BSpline(11) = {1:3} Using 8;
Compound Spline(12) = {1, 99} Using 5;
