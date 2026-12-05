SetFactory("OpenCASCADE");
General.Terminal = 1;
Box(1) = {0,0,0,1,1};
Sphere(2) = {0,0,0};
Cylinder(3) = {0,0,0,0,0,0,1};
Cone(4) = {0,0,0,0,0,1,0,0};
Torus(5) = {0,0,0,1};
Wedge(6) = {0,0,0,1,1};
Rectangle(7) = {0,0,0,1};
Disk(8) = {0,0,0};
Box(9) = {0,0,0,0,1,1};
Sphere(10) = {0,0,0,-1};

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
