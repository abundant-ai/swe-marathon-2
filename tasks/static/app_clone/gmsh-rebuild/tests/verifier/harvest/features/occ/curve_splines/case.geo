SetFactory("OpenCASCADE");
General.Terminal = 1;
Mesh.MeshSizeMax = 0.25;

For i In {1:8}
  Point(i) = {Cos(2*Pi*i/8), Sin(2*Pi*i/8), 0.1*i};
EndFor
Spline(1) = {1:8};
BSpline(2) = {1:8};
Bezier(3) = {1:5};
Spline(4) = {1:8,1};     // periodic spline
BSpline(5) = {1:8,1};    // periodic bspline
Line(6) = {1,5};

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
