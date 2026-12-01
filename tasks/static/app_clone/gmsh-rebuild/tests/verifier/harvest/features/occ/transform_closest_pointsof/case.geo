SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Box(1) = {0,0,0,1,1,1}; Box(2) = {2,0,0,1,1,1}; Box(3) = {4,0,0,1,1,1};
c[] = Closest{5,0.5,0.5}{ Volume{:}; };
Printf("closest vol %g", c[0]);
c2[] = Closest{0,0,-1}{ Surface{:}; };
Printf("closest surf %g", c2[0]);
p[] = PointsOf{ Volume{2}; };
Printf("pointsof n=%g", #p[]);
b[] = CombinedBoundary{ Volume{:}; };
Printf("combined n=%g", #b[]);
ob[] = OrientedCombinedBoundary{ Volume{1,2}; };
Printf("ocomb n=%g first=%g", #ob[], ob[0]);
o2[] = OrientedBoundary{ Surface{1}; };
Printf("obnd %g %g %g %g", o2[0], o2[1], o2[2], o2[3]);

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
