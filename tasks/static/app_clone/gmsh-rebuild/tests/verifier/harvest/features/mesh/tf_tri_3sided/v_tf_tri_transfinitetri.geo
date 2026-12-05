Point(1)={0,0,0,1}; Point(2)={1,0,0,1}; Point(3)={0.3,0.8,0,1};
Line(1)={1,2}; Circle(2)={2,1,3}; Line(3)={3,1};
Curve Loop(1)={1,2,3}; Plane Surface(1)={1};
Transfinite Curve{1:3} = 6;
Transfinite Surface{1} = {1,2,3} Right;
Mesh.TransfiniteTri = 1;
