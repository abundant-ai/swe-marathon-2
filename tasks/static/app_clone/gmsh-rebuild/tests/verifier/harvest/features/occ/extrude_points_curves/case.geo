SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Point(1) = {0,0,0};
a[] = Extrude{1,0,0}{ Point{1}; Layers{5}; };
b[] = Extrude{0,1,0}{ Curve{a[1]}; Layers{3}; Recombine; };
Printf("a=%g %g b=%g %g", a[0], a[1], b[0], b[1]);
Point(50) = {0.5,0,0};
c[] = Extrude{{0,0,1},{0,0,0},Pi/2}{ Point{50}; };
Circle(20) = {3,0,0,0.5};
d[] = Extrude{0,0,1}{ Curve{20}; };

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
