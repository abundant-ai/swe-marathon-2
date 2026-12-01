SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {0.5,-0.2,0.1}; Point(3) = {1,0,0};
Point(4) = {1.2,0.5,0.2}; Point(5) = {1,1,0}; Point(6) = {0.5,1.2,0.1};
Point(7) = {0,1,0}; Point(8) = {-0.2,0.5,0.3};
BSpline(1) = {1,2,3}; BSpline(2) = {3,4,5}; BSpline(3) = {5,6,7}; BSpline(4) = {7,8,1};
Curve Loop(1) = {1,2,3,4};
BSpline Surface(1) = {1};
Point(11) = {3,0,0}; Point(12) = {3.5,-0.2,0.2}; Point(13) = {4,0,0}; Point(14) = {3.5,1,0.4};
Bezier(11) = {11,12,13}; Bezier(12) = {13,14,11};
Curve Loop(102) = {11,12};
Bezier Surface(2) = {102};
Point(21) = {6,0,0}; Point(22) = {7,0,0.3}; Point(23) = {8,0,0}; Point(24) = {7,1,0.5}; Point(25) = {7,2,0};
Bezier(21) = {21,22,23}; Bezier(22) = {23,24,25}; Point(26) = {6.3,1.2,0.2};
Bezier(23) = {25,26,21};
ll = newll; Curve Loop(ll) = {21,22,23};
Bezier Surface(3) = {ll};

p_[] = Point{:}; c_[] = Curve{:}; s_[] = Surface{:}; v_[] = Volume{:};
Printf("counts %g %g %g %g", #p_[], #c_[], #s_[], #v_[]);
For i_ In {0:#v_[]-1}
  Printf("V%g mass=%.6g", v_[i_], Mass Volume{v_[i_]});
EndFor
For i_ In {0:#s_[]-1}
  Printf("S%g area=%.6g", s_[i_], Mass Surface{s_[i_]});
EndFor
For i_ In {0:#c_[]-1}
  Printf("C%g len=%.6g", c_[i_], Mass Curve{c_[i_]});
EndFor
