
lc = 0.4;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
v2[] = Translate {2, 0, 0} { Duplicata { Volume{e[1]}; } };
v3[] = Rotate {{0, 1, 0}, {0, 0, 0}, Pi/4} { Duplicata { Volume{e[1]}; } };
v4[] = Symmetry {0, 0, 1, 0} { Duplicata { Volume{e[1]}; } };
v5[] = Dilate {{0, 0, 0}, 0.5} { Duplicata { Volume{e[1]}; } };
Printf("vols %g %g %g %g", v2[0], v3[0], v4[0], v5[0]);
Translate {0, 5, 0} { Volume{v5[0]}; }
cnt_Volume[] = Volume{:};
Printf("nv %g", #cnt_Volume[]);
