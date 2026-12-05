SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {0,1,0};
Circle(1) = {2,1,3};                 // 3-point arc
Circle(2) = {0,0,1, 0.5};            // full circle
Circle(3) = {0,0,2, 0.5, 0, Pi/3};   // arc with angles
Circle(4) = {0,0,3, 0.5, Pi/2};      // arc with one angle
Circle(5) = {0,0,4, 0.5, 0, Pi} Plane{1,1,0};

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
