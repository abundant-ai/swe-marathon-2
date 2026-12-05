SetFactory("OpenCASCADE");
General.Terminal = 1;
Ellipse(1) = {0,0,0, 1, 2};
Ellipse(2) = {0,0,0, 1};
Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {0,3,0}; Point(4) = {-1,0,0};
Ellipse(3) = {2,1,3,4};
Point(5) = {4,0,0}; Point(6) = {6,0,0}; Point(7) = {2,0,0};
Ellipse(4) = {6,5,6,7};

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
