SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Box(1) = {0,0,0,1,1,1};
Rectangle(200) = {0.2,0.2,0.5,0.6,0.6};
Point(100) = {0.5,0.5,0.25};
Point(101) = {0.1,0.1,0.1}; Point(102) = {0.9,0.9,0.9};
Line(100) = {101,102};
r[] = BooleanFragments{ Volume{1}; Delete; }{ Surface{200}; Curve{100}; Point{100}; Delete; };
Printf("frag n=%g", #r[]);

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
