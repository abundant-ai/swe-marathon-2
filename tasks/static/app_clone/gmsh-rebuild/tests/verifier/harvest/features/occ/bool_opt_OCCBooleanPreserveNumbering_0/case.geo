SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Geometry.OCCBooleanPreserveNumbering = 0;
Box(1) = {0,0,0,1,1,1}; Box(2) = {1,0,0,1,1,1}; Box(3) = {0,1,0,2,1,1};
Point(50) = {0.5,0.5,0.5};
Rectangle(60) = {0.2,0.2,0.3,0.5,0.5};
r[] = BooleanFragments{ Volume{1,2,3}; Delete; }{ Point{50}; Surface{60}; Delete; };
Printf("n=%g", #r[]);
Box(10) = {4,0,0,1,1,1}; Box(11) = {4.5,0,0,1,1,1};
BooleanUnion{ Volume{10}; Delete; }{ Volume{11}; Delete; }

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
