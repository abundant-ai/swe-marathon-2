lc = 0.1;
Point(1)={0,0,0,lc}; Point(2)={1,0,0,lc}; Point(3)={1,1,0,lc}; Point(4)={0,1,0,lc};
Point(5)={0.5,0.5,0,lc}; Point(6)={0.7,0.5,0,lc}; Point(7)={0.3,0.5,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={4,3}; Line(4)={1,4};
Circle(5)={6,5,7}; Circle(6)={7,5,6};
Curve Loop(1)={1,2,-3,-4}; Curve Loop(2)={5,6}; Plane Surface(1)={1,2};
Periodic Curve{3} = {1} Translate{0,1,0};
Periodic Curve{2} = {4} Translate{1,0,0};
Mesh.ElementOrder = 2;
