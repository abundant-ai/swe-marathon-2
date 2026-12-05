lc = 0.25;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Recombine Surface{1};
out[] = Extrude{0,0,1}{Surface{1}; Layers{3}; Recombine; QuadTriAddVerts RecombLaterals;};
// second volume next to the lateral surface x=1
Point(1010)={2,0,0,lc}; Point(1011)={2,1,0,lc};
Line(1020)={2,1010}; Line(1021)={1010,1011}; Line(1022)={1011,3};
Curve Loop(1020)={1020,1021,1022,-2}; Plane Surface(1020)={1020};
v2[] = Extrude{0,0,1}{Surface{1020};};
