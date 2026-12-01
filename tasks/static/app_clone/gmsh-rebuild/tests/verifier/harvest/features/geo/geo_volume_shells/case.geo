
lc = 0.4;
Point(1) = {0, 0, 0, lc}; Point(2) = {2, 0, 0, lc}; Point(3) = {2, 2, 0, lc}; Point(4) = {0, 2, 0, lc};
Line(1) = {1, 2}; Line(2) = {2, 3}; Line(3) = {3, 4}; Line(4) = {4, 1};
Curve Loop(1) = {1:4}; Plane Surface(1) = {1};
out[] = Extrude {0, 0, 2} { Surface{1}; };
Point(20) = {0.5, 0.5, 0.5, lc}; Point(21) = {1.5, 0.5, 0.5, lc}; Point(22) = {1.5, 1.5, 0.5, lc}; Point(23) = {0.5, 1.5, 0.5, lc};
Line(40) = {20, 21}; Line(41) = {21, 22}; Line(42) = {22, 23}; Line(43) = {23, 20};
Curve Loop(40) = {40:43}; Plane Surface(40) = {40};
in[] = Extrude {0, 0, 1} { Surface{40}; };
Surface Loop(100) = {1, out[0], out[2], out[3], out[4], out[5]};
Surface Loop(101) = {40, in[0], in[2], in[3], in[4], in[5]};
Delete { Volume{out[1]}; }
Volume(200) = {100, 101};
cnt_Volume[] = Volume{:};
Printf("vols %g", #cnt_Volume[]);
