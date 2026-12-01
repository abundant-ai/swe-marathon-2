
Point(1) = {0, 0, 0}; Point(2) = {1, 0, 0}; Point(3) = {1, 1, 0};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 1};
Curve Loop(1) = {1, 2, 3};
Sphere(1) = {0, 0, 0, 1};
Sphere(2) = {1};
Box(1) = {0, 0, 0, 1, 1, 1};
Cylinder(2) = {0, 0, 0, 1, 0, 0, 1};
Rectangle(1) = {0, 0, 0, 1, 1};
Disk(2) = {0, 0, 0, 1};
Torus(3) = {0, 0, 0, 1, 0.2};
Cone(4) = {0, 0, 0, 1, 0, 0, 1, 0.5};
Wedge(5) = {0, 0, 0, 1, 1, 1};
BSpline Surface(10) = {1};
Bezier Surface(11) = {1};
ThruSections(12) = {1};
Ruled ThruSections(13) = {1};
Extrude {Curve{1};} Using Wire{1}
Fillet{1}{1}{0.1}
Chamfer{1}{1}{1}{0.1}
BooleanUnion{ Curve{1}; Delete; }{ Curve{2}; Delete; }
ShapeFromFile("x.brep");
HealShapes;
SetFactory("Nonexistent");
SetFactory("Built-in");
Printf("done");
