SetFactory("OpenCASCADE");
General.Terminal = 1;
Point(1) = {0,0,0}; Point(2) = {1,1,0}; Point(3) = {0,1,0}; Point(4) = {1,0,0};
Line(1) = {1,2}; Line(2) = {3,4};
Circle(3) = {0.5,0.5,0,0.3};
r[] = BooleanFragments{ Curve{1}; Delete; }{ Curve{2,3}; Delete; };
Printf("n=%g", #r[]);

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
