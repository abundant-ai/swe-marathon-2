
DefineConstant[
  a = {1.5, Min 0, Max 3, Step 0.5, Name "Parameters/1a", Label "Param A",
       Help "help text", Units "m", Highlight "LightYellow", Visible 1},
  b = {2, Choices {1 = "one", 2 = "two", 3 = "three"}, Name "Parameters/2b"},
  c = {0, Choices {0, 1}, Name "Parameters/3check", ReadOnly 1},
  d = {10, Range {0, 100}, Name "Parameters/4d", ReadOnlyRange 1, AutoCheck 0},
  e = {5, Min 1, Name "Parameters/5e", NeverChanged 1, ChangedValue 3, Closed 1},
  f = {4, Max 9, Name "Parameters/6f", Loop 1, Graph "0100", Kind "x"},
  l() = {{1, 2, 3}, Name "Parameters/7list"},
  s = {"str", Name "Parameters/8s", Choices {"str", "abc"}, Kind "file", MultipleSelection "1"},
  t = {"plain", Name "Parameters/9t", Path "Sub", Macro "M", GmshOption "Mesh.Algorithm",
       ServerAction "x", ShortHelp "short"},
  u = 7,
  v = "strval",
  w
];
Printf("a=%g b=%g c=%g d=%g e=%g f=%g u=%g w=%g", a, b, c, d, e, f, u, w);
Printf("l: %g %g %g", l());
Printf(s); Printf(t); Printf(v);
Printf("onelab a=%g", GetNumber("Parameters/1a"));
Printf("onelab missing=%g %g", GetNumber("Parameters/none"), GetNumber("Parameters/none", 42));
Printf(GetString("Parameters/8s"));
Printf(StrCat("[", GetString("Parameters/none"), "]"));
Printf(GetString("Parameters/none", "dflt"));
SetNumber("Parameters/1a", 2.5);
SetString("Parameters/8s", "abc");
Printf("after set: %g", GetNumber("Parameters/1a"));
Printf(GetString("Parameters/8s"));
x = DefineNumber[3, Name "Other/x", Min 1, Max 5, Step 1];
y = DefineString["hello", Name "Other/y", Choices {"hello", "bye"}];
Printf("x=%g", x); Printf(y);
DefineConstant[ a = 99 ];
Printf("a still %g", a);
UndefineConstant[ "Other/x" ];
Printf("x after undef %g", GetNumber("Other/x", -1));
