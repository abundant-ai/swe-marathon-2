SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

Rectangle(1) = {0,0,0,1,1}; Rectangle(2) = {0.5,0.5,0,1,1}; Disk(3) = {0,0,0,0.3};
BooleanUnion{ Surface{1}; Delete; }{ Surface{2,3}; Delete; }
Rectangle(10) = {3,0,0,1,1}; Disk(11) = {3.5,0.5,0,0.3};
BooleanDifference{ Surface{10}; Delete; }{ Surface{11}; Delete; }
Rectangle(20) = {6,0,0,1,1}; Disk(21) = {6,0,0,0.5};
BooleanIntersection{ Surface{20}; Delete; }{ Surface{21}; Delete; }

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
