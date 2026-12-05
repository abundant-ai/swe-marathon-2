lc = 0.1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1.5,0.4,0,lc}; Point(4)={2,0.4,0,lc};
Line(1)={1,2}; Spline(2)={2,3,4};
e[] = Extrude{Curve{1,2}; Layers{{1,1,1,1},{0.01,0.025,0.045,0.07}}; Recombine;};
Printf("extruded %g", #e[]);
