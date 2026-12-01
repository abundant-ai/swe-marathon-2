SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;
Geometry.OCCFixDegenerated=0; Geometry.OCCFixSmallEdges=0; Geometry.OCCFixSmallFaces=0; Geometry.OCCSewFaces=0; Geometry.OCCMakeSolids=0;

Point(1) = {0,0,0}; Point(2) = {1,0,0}; Point(3) = {1,1e-5,0}; Point(4) = {1,1,0}; Point(5) = {0,1,0};
Line(1) = {1,2}; Line(2) = {2,3}; Line(3) = {3,4}; Line(4) = {4,5}; Line(5) = {5,1};
Curve Loop(1) = {1:5};
Plane Surface(1) = {1};
Box(2) = {2,0,0,1,1,1};
s[] = Boundary{Volume{2};}; Delete{ Volume{2}; }
HealShapes;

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
