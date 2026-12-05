SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {2,0,0}; Point(3) = {0,1,0}; Point(4) = {-2,0,0};
Ellipse(1) = {2,1,3};          // 3 points: start=major
Ellipse(2) = {2,1,2,3};        // start, center, major, end
Ellipse(3) = {0,0,1, 2, 1};     // full ellipse
Ellipse(4) = {0,0,2, 2, 1, Pi/2};
Ellipse(5) = {0,0,3, 2, 1, -Pi/4, Pi/4};
Ellipse(6) = {0,0,4, 2, 1, 0, Pi} Plane{0,1,1};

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
