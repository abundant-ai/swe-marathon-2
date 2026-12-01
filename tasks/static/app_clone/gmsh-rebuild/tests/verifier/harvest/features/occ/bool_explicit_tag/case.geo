SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Box(1) = {0,0,0,1,1,1};
Cylinder(2) = {0.5,0.5,-1, 0,0,3, 0.2};
BooleanDifference(10) = { Volume{1}; Delete; }{ Volume{2}; Delete; };
Box(3) = {2,0,0,1,1,1}; Box(4) = {2.5,0,0,1,1,1};
BooleanUnion(20) = { Volume{3}; Delete; }{ Volume{4}; Delete; };
Box(5) = {5,0,0,1,1,1}; Sphere(6) = {5,0,0,0.5};
BooleanIntersection(30) = { Volume{5}; Delete; }{ Volume{6}; Delete; };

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
