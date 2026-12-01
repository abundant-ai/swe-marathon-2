
lc = 0.4;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
t[] = Translate {3, 0, 0} { Duplicata { Volume{e[1]}; } };
Point(100) = {5, 5, 5};
Point(101) = {6, 5, 5};
Line(100) = {100, 101};
Delete { Point{2}; }
Delete { Curve{1}; }
Delete { Volume{e[1]}; }
cnt_Volume[] = Volume{:}; cnt_Surface[] = Surface{:};
Printf("after delete vol: v=%g s=%g", #cnt_Volume[], #cnt_Surface[]);
Recursive Delete { Volume{t[0]}; }
cnt_Volume[] = Volume{:}; cnt_Surface[] = Surface{:}; cnt_Curve[] = Curve{:}; cnt_Point[] = Point{:};
Printf("after recursive: v=%g s=%g c=%g p=%g", #cnt_Volume[], #cnt_Surface[], #cnt_Curve[], #cnt_Point[]);
Delete { Point{100}; }
Recursive Delete { Curve{100}; }
cnt_Point[] = Point{:};
Printf("p=%g", #cnt_Point[]);
Delete { Surface{999}; }
Delete { Point{:}; }
Delete All;
cnt_Point[] = Point{:};
Printf("after delete all p=%g", #cnt_Point[]);
