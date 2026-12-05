SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {1,1,0}; Point(3) = {2,0,0}; Point(4) = {3,1,0}; Point(5) = {4,0,0};
Nurbs(1) = {1,2,3,4,5} Knots {0,0,0,0.5,1,1,1} Order 2;
Nurbs(2) = {1,2,3,4,5} Knots {0,0,0,0,0.5,1,1,1,1} Order 3;
Nurbs(3) = {1,2,3,4,5} Knots {0,0,1,1} Order 2;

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
