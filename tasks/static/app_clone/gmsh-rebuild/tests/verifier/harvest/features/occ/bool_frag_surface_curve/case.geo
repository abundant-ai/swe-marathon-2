SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Rectangle(1) = {0,0,0,1,1};
Point(10) = {-0.5,0.5,0}; Point(11) = {1.5,0.5,0}; Line(10) = {10,11};
Point(12) = {0.3,0.2,0}; Point(13) = {0.3,0.8,0}; Line(11) = {12,13};
Point(14) = {0.7,0.7,0};
BooleanFragments{ Surface{1}; Delete; }{ Curve{10,11}; Point{14}; Delete; }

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
