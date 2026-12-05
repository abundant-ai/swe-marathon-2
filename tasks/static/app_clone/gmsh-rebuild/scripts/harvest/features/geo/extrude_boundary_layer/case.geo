
lc = 0.1;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
Mesh 2;
bl[] = Extrude { Surface{1}; Layers{ {2, 2}, {0.02, 0.05} }; Recombine; };
Printf("bl %g %g", #bl[], bl[0]);
Save "bl.msh";
