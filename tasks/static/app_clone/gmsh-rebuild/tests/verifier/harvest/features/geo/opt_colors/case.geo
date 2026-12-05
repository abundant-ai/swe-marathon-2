lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};

General.Color.Background = Red;
Geometry.Color.Points = {255, 0, 0};
Geometry.Color.Curves = {0, 255, 0, 128};
Geometry.Color.Surfaces = Geometry.Color.Curves;
Mesh.Color.Triangles = Orange;
Mesh.Color.Zero = LightBlue;
cname = "DarkGreen";
Mesh.Color.One = cname;
Mesh.Color.Two = NoSuchColor;
Mesh.Color.Nope = Red;
Nope.Color.Points = Red;
Color Blue { Surface{1}; }
Recursive Color Yellow { Curve{1, 2}; }
Color {10, 20, 30} { Point{3}; }
Color Purple { Point{99}; }
Printf("surf %g %g %g %g", Color Surface{1});
Printf("curve %g %g %g %g", Color Curve{1});
Printf("bg %g", General.Color.Background);
