SetFactory("OpenCASCADE");
General.Terminal = 1;
Geometry.OCCTargetUnit = "FT";
Mesh.MeshSizeMax = 0.3;
v() = ShapeFromFile("shape.step");
b() = BoundingBox Volume{1};
Printf("bb %g %g %g %g %g %g", b(0),b(1),b(2),b(3),b(4),b(5));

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
