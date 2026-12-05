lc = 0.3;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc};
Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};

t[] = Translate {2, 0, 0} { Duplicata { Surface{1}; } };
Printf("translate dup -> %g", t[0]);
r[] = Rotate {{0, 0, 1}, {0, 0, 0}, Pi/2} { Duplicata { Surface{1}; } };
Printf("rotate dup -> %g", r[0]);
s[] = Symmetry {1, 0, 0, 0} { Duplicata { Surface{1}; } };
Printf("symmetry dup -> %g", s[0]);
d[] = Dilate {{0, 0, 0}, 0.5} { Duplicata { Surface{1}; } };
Printf("dilate -> %g", d[0]);
d2[] = Dilate {{0, 0, 0}, {2, 1, 1}} { Duplicata { Surface{1}; } };
Printf("dilate aniso -> %g", d2[0]);
Translate {0, 3, 0} { Point{1}; }
Rotate {{1, 0, 0}, {0, 0, 0}, Pi} { Curve{3}; }
p[] = Duplicata { Point{2}; Curve{1}; };
Printf("dup points/curves %g", #p[]);
Translate {0, 0, 1} { Duplicata { Point{99}; } }
a[] = Affine {1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0} { Duplicata { Surface{1}; } };
Printf("affine n %g", #a[]);
Symmetry {0, 1, 0, -5} { Surface{t[0]}; }
Dilate {{1, 1, 0}, -1} { Surface{d[0]}; }
