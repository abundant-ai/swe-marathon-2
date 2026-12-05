// NACA 0012 in a box
N = 25; lcf = 0.2; lcw = 0.03;
For i In {0:N-1}
  x = 0.5*(1-Cos(Pi*i/(N-1)));
  yt = 0.6*(0.2969*Sqrt(x)-0.1260*x-0.3516*x^2+0.2843*x^3-0.1015*x^4);
  Point(100+i) = {x, yt, 0, lcw};
  If(i > 0)
    Point(200+i) = {x, -yt, 0, lcw};
  EndIf
EndFor
Spline(1) = {100:100+N-1};
Spline(2) = {100, 201:200+N-1};
Line(3) = {100+N-1, 200+N-1};
Point(1)={-1,-1,0,lcf}; Point(2)={2.5,-1,0,lcf}; Point(3)={2.5,1,0,lcf}; Point(4)={-1,1,0,lcf};
Line(11)={1,2}; Line(12)={2,3}; Line(13)={3,4}; Line(14)={4,1};
Curve Loop(1)={11,12,13,14}; Curve Loop(2)={1,3,-2};
Plane Surface(1)={1,2};
Physical Curve("airfoil")={1,2,3}; Physical Surface("air")={1};
Field[1] = BoundaryLayer; Field[1].CurvesList = {1,2,3}; Field[1].Size = 0.003;
Field[1].Thickness = 0.02; Field[1].Ratio = 1.3; Field[1].Quads = 1; BoundaryLayer Field = 1;
Field[2] = Distance; Field[2].CurvesList = {1,2,3}; Field[2].Sampling = 40;
Field[3] = Threshold; Field[3].InField = 2; Field[3].SizeMin = 0.02; Field[3].SizeMax = 0.2; Field[3].DistMin = 0.05; Field[3].DistMax = 0.8;
Background Field = 3;
