SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Rectangle(1) = {0,0,0,4,4};
Circle(10) = {1,1,0,0.4}; Circle(11) = {3,3,0,0.4}; Circle(12) = {3,1,0,0.3};
Curve Loop(2) = {10}; Curve Loop(3) = {11}; Curve Loop(4) = {12};
c[] = Boundary{Surface{1};};
Curve Loop(5) = c[];
Plane Surface(2) = {5,2,3,4};
Recursive Delete{ Surface{1}; }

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
