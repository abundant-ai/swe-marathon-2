lc = 0.3;
Point(1) = {0,0,0,lc};
l[] = Extrude{1,0,0}{Point{1};};
s[] = Extrude{0,1,0}{Curve{l[1]};};
v[] = Extrude{0,0,1}{Surface{s[1]};};
b[] = Boundary{Volume{v[1]};};
Delete{Volume{v[1]};}
bl1[] = Extrude{Surface{b[0],b[1],b[2]}; Layers{{1,1},{0.03,0.08}}; Recombine; Using Index[0];};
bl2[] = Extrude{Surface{b[3],b[4],b[5]}; Layers{{1,1},{0.03,0.08}}; Recombine; Using Index[1];};
