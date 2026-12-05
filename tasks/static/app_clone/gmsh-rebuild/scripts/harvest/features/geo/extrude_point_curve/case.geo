
Point(1) = {0, 0, 0, 0.2};
p[] = Extrude {1, 0, 0} { Point{1}; };
Printf("point extrude: %g %g", p[0], p[1]);
q[] = Extrude {{0, 0, 1}, {0, 0, 0}, Pi/2} { Point{p[0]}; };
Printf("point rotate: %g %g", q[0], q[1]);
r[] = Extrude {{0, 0, 1}, {0, 0, 1}, {0, 0, 0}, Pi/2} { Point{q[0]}; };
Printf("point twist: %g %g", r[0], r[1]);
c[] = Extrude {0, 1, 0} { Curve{p[1]}; };
Printf("curve extrude: %g %g %g %g", #c[], c[0], c[1], c[2]);
d[] = Extrude {{1, 0, 0}, {0, 0, 0}, Pi/3} { Curve{q[1]}; Layers{4}; };
Printf("curve rotate: %g", #d[]);
e[] = Extrude {0, 0, 1} { Point{99}; };
Printf("bad: %g", #e[]);
