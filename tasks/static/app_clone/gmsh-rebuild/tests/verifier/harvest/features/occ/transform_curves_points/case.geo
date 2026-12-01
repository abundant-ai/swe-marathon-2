SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {1,0,0};
Line(1) = {1,2};
Circle(2) = {0,0,0,0.5};
Rotate{{0,0,1},{0,0,0},Pi/2}{ Duplicata{ Curve{1}; } }
Dilate{{0,0,0},3}{ Duplicata{ Curve{2}; } }
Translate{0,0,1}{ Point{1}; }
Symmetry{0,1,0,-0.5}{ Duplicata{ Curve{1,2}; } }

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
