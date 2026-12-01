lc = 0.3;
Point(1) = {0,0,0,lc};
l[] = Extrude{1,0,0}{Point{1};};
s[] = Extrude{0,1,0}{Curve{l[1]};};
v[] = Extrude{0,0,1}{Surface{s[1]};};
b[] = Boundary{Volume{v[1]};};
Delete{Volume{v[1]};}
View "thick" {
SH(-1,-1,-1, 2,-1,-1, 2,2,-1, -1,2,-1, -1,-1,2, 2,-1,2, 2,2,2, -1,2,2){1,1,1,1,3,3,3,3};
};
bl[] = Extrude{Surface{b[]}; Layers{{1,1},{0.02,0.06}}; Recombine; Using View[0];};
