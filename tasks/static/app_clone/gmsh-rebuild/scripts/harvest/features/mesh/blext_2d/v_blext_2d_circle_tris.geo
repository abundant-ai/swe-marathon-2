lc = 0.08;
Point(1)={0,0,0,lc}; Point(2)={0.5,0,0,lc}; Point(3)={-0.5,0,0,lc};
Circle(1)={2,1,3}; Circle(2)={3,1,2};
e[] = Extrude{Curve{1,2}; Layers{{2,3},{0.03,0.1}};};
