SetFactory("OpenCASCADE");
General.Terminal = 1;
Box(1) = {0,0,0,1,1,1}; Box(2) = {5,5,5,1,1,1};
r[] = BooleanIntersection{ Volume{1}; Delete; }{ Volume{2}; Delete; };
Printf("n=%g", #r[]);
r2[] = BooleanDifference{ Volume{77}; }{ Volume{78}; };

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
