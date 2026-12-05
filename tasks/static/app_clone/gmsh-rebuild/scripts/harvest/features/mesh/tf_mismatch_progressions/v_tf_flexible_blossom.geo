Point(1)={0,0,0,1}; Point(2)={2,0,0,1}; Point(3)={2.3,1,0,1}; Point(4)={-0.2,1.2,0,1};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Curve Loop(1)={1,2,3,4}; Plane Surface(1)={1};
Transfinite Curve{1,3} = 9; Transfinite Curve{2,4} = 5;
Transfinite Surface{1};
Recombine Surface{1};
Mesh.FlexibleTransfinite = 1;
Mesh.RecombinationAlgorithm = 1;
Mesh.MeshSizeFactor = 0.5;
