lc = 0.15;
Point(1)={0,0,0,lc}; Point(2)={0.5,0,0,lc}; Point(3)={0,0.5,0,lc}; Point(4)={-0.5,0,0,lc}; Point(5)={0,-0.5,0,lc};
Circle(1)={2,1,3}; Circle(2)={3,1,4}; Circle(3)={4,1,5}; Circle(4)={5,1,2};
c[] = Extrude{0,0,1}{Curve{1:4};};
bl[] = Extrude{Surface{c[1],c[5],c[9],c[13]}; Layers{{1,1,1},{0.01,0.03,0.06}}; Recombine;};
Mesh 3;
SetOrder 2;
OptimizeMesh "HighOrderFastCurving";
Save "out.msh";
