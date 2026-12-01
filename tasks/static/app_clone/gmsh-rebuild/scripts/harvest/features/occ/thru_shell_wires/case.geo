SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1,0}; Point(4) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,1};
Wire(1) = {1,2,3,4};
Circle(5) = {0.5,0.5,1,0.4};
Wire(2) = {5};
s[] = ThruSections{1,2};
Printf("shell surfaces %g", #s[]);
Point(10) = {3,0,0}; Point(11) = {4,0,0}; Line(10) = {10,11}; Wire(10) = {10};
Point(12) = {3,0,1}; Point(13) = {4,0.5,1}; Line(11) = {12,13}; Wire(11) = {11};
t[] = Ruled ThruSections{10,11};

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
