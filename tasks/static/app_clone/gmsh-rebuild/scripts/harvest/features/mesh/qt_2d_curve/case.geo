lc = 0.2;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc};
Line(1)={1,2};
Extrude{0,1,0}{Curve{1}; Layers{4}; QuadTriAddVerts;}
