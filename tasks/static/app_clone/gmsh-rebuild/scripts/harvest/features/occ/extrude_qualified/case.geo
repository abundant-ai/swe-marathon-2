SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Rectangle(1) = {0,0,0,1,1};
out[] = Extrude{0,0,1}{ Surface{1}; Layers{3}; };
Printf("top=%g vol=%g n=%g", out[0], out[1], #out[]);
For i In {0:#out[]-1}
  Printf("out[%g]=%g", i, out[i]);
EndFor
Physical Surface("top") = out[0];
Physical Volume("v") = out[1];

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
