
DefineConstant[ n = {1, Name "P/n"}, m = 5, str = "def", lst() = {{1, 2}} ];
DefineConstant[ o = {"x", Name "P/o"} ];
Printf("n=%g m=%g #lst=%g", n, m, #lst());
Printf(str); Printf(o);
For i In {0:#lst()-1}
  Printf("lst %g", lst(i));
EndFor
Printf("Mesh.Algorithm=%g", Mesh.Algorithm);
Printf(General.GraphicsFont);
