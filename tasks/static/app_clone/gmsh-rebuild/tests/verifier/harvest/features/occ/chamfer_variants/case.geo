SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Box(1) = {0,0,0,1,1,1};
Chamfer{1}{1}{1}{0.1}
Box(2) = {2,0,0,1,1,1};
c[] = Boundary{Volume{2};};
e[] = Boundary{Surface{c[0]};};
Chamfer{2}{e[0],e[1]}{c[0],c[0]}{0.1,0.2,0.05,0.1}
Box(3) = {4,0,0,1,1,1};
c3[] = Boundary{Volume{3};};
e3[] = Boundary{Surface{c3[1]};};
Chamfer{3}{e3[0],e3[1]}{c3[1],c3[1]}{0.1,0.2}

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
