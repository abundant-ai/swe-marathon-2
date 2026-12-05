SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Disk(1) = {0,0,0,0.2};
Point(10) = {0,0,0}; Point(11) = {0,0,1}; Point(12) = {1,0,2}; Point(13) = {2,0,2};
BSpline(10) = {10,11,12,13};
Wire(101) = {10};
Extrude{ Surface{1}; } Using Wire {101}
Circle(20) = {3,0,0,0.2};
w = newll; Wire(w) = {10};
Extrude{ Curve{20}; } Using Wire {w}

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
