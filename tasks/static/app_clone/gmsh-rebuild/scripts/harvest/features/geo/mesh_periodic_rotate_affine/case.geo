
lc = 0.4;
Point(1) = {0, 0, 0, lc}; Point(2) = {1, 0, 0, lc}; Point(3) = {1, 1, 0, lc}; Point(4) = {0, 1, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
e[] = Extrude {0, 0, 1} { Surface{1}; };
Periodic Surface {e[0]} = {1} Translate {0, 0, 1};
Periodic Surface {e[3]} = {e[5]} Affine {1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
Periodic Surface {e[2]} = {e[4]} Rotate {{0, 0, 1}, {0.5, 0.5, 0}, Pi};
Periodic Surface 1 {1, 2, 3, 4} = 1 {1, 2, 3, 4};
Periodic Surface {e[0]} = {1} Affine {1, 0, 0};
