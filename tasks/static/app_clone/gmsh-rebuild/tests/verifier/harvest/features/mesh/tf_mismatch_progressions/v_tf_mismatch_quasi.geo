Point(1)={0,0,0,1}; Point(2)={2,0,0,1}; Point(3)={2.3,1,0,1}; Point(4)={-0.2,1.2,0,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Transfinite Curve{1} = 8; Transfinite Curve{3} = 5; Transfinite Curve{2,4} = 4;
Transfinite Surface{1};
Mesh.QuasiTransfinite = 1;
Recombine Surface{1};
