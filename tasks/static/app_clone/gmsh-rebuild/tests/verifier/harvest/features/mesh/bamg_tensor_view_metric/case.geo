lc = DefineNumber[0.12];
Point(1)={0,0,0,lc}; Point(2)={2,0,0,lc}; Point(3)={2,1,0,lc}; Point(4)={0,1,0,lc};
Line(1)={1,2}; Line(2)={2,3}; Line(3)={3,4}; Line(4)={4,1};
Point(5)={0.6,0.5,0,lc}; Point(6)={0.8,0.5,0,lc}; Point(7)={0.6,0.7,0,lc};
Point(8)={0.4,0.5,0,lc}; Point(9)={0.6,0.3,0,lc};
Circle(5)={6,5,7}; Circle(6)={7,5,8}; Circle(7)={8,5,9}; Circle(8)={9,5,6};
Curve Loop(1)={1,2,3,4}; Curve Loop(2)={5,6,7,8};
Plane Surface(1)={1,2};
Physical Curve("wall")={5,6,7,8}; Physical Curve("outer")={1,2,3,4}; Physical Surface("fluid")={1};
View "metric" {
TT(0,0,0, 2,0,0, 2,1,0){400,0,0,0,25,0,0,0,1, 400,0,0,0,25,0,0,0,1, 100,0,0,0,100,0,0,0,1};
TT(0,0,0, 2,1,0, 0,1,0){400,0,0,0,25,0,0,0,1, 100,0,0,0,100,0,0,0,1, 25,0,0,0,400,0,0,0,1};
};
Field[1] = PostView; Field[1].ViewIndex = 0;
Background Field = 1;
Mesh.Algorithm = 7;
