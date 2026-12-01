SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Circle(1) = {0,0,0,1}; Curve Loop(1) = {1};
Circle(2) = {0,0,1,0.5}; Curve Loop(2) = {2};
Circle(3) = {0,0,2,1}; Curve Loop(3) = {3};
ThruSections(1) = {1,2,3};
Circle(14) = {3,0,0,1}; Curve Loop(14) = {14};
Circle(15) = {3,0,1,0.5}; Curve Loop(15) = {15};
Circle(16) = {3,0,2,1}; Curve Loop(16) = {16};
Ruled ThruSections(2) = {14,15,16};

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
