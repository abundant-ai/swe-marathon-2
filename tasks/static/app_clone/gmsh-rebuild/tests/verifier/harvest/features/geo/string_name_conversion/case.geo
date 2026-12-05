
For i In {1:3}
  var~{i} = i * 10;
  str~{i} = Sprintf("val%g", i);
EndFor
Printf("%g %g %g", var~{1}, var_2, var~{3});
Printf(str~{2});
n = StringToName["var_3"];
Printf("%g", n);
Printf("%g", S2N["var_1"]);
Printf(NameToString[var_2]);
Printf(N2S[var_1]);
S2N["dyn"] = 42;
Printf("%g", dyn);
a~{1}~{2} = 5;
Printf("%g", a_1_2);
